from __future__ import annotations

import os
import tempfile
import time
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

import httpx
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from pymongo import MongoClient

from shared.auth_deps import (
    TokenUser,
    ensure_course_access,
    get_current_user,
    is_admin,
    require_min_role,
)
from shared.config import get_settings
from shared.course_loader import get_course, validate_course_id
from shared.envelope import SourceRef, build_envelope
from shared.guardrails import (
    ALLOWED_AUDIO_EXTENSIONS,
    ALLOWED_AUDIO_MIMES,
    ALLOWED_IMAGE_EXTENSIONS,
    ALLOWED_IMAGE_MIMES,
    strip_prompt_injection,
    validate_upload,
)
from shared.llm_router import generate_structured
from shared.prompts import load_prompt, render_prompt

app = FastAPI(title="KLH-AI Tutor Practice Service", version="1.0.0")

_mongo_client: Optional[MongoClient] = None
_whisper_model = None
_DIFFICULTIES = ["beginner", "intermediate", "exam"]


def get_db():
    global _mongo_client
    s = get_settings()
    if _mongo_client is None:
        _mongo_client = MongoClient(s.mongo_uri, serverSelectionTimeoutMS=2500)
    return _mongo_client[s.mongo_db]


def _get_whisper():
    global _whisper_model
    if _whisper_model is None:
        from faster_whisper import WhisperModel

        _whisper_model = WhisperModel(get_settings().whisper_model, device="cpu", compute_type="int8")
    return _whisper_model


def _transcribe_audio_bytes(data: bytes, suffix: str = ".webm") -> str:
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(data)
        tmp_path = tmp.name
    try:
        model = _get_whisper()
        segments, _info = model.transcribe(tmp_path, beam_size=1)
        return " ".join(seg.text.strip() for seg in segments).strip()
    finally:
        try:
            os.remove(tmp_path)
        except Exception:
            pass


def _retrieve_via_rag(course_id: str, query: str, auth_header: str, top_k: int = 5) -> List[Dict[str, Any]]:
    s = get_settings()
    try:
        with httpx.Client(timeout=25.0) as client:
            resp = client.post(
                f"{s.rag_service_url}/rag/retrieve",
                headers={"Authorization": auth_header},
                json={"course_id": course_id, "query": query, "top_k": top_k},
            )
            if resp.status_code == 200:
                return resp.json().get("chunks", [])
    except Exception:
        pass
    return []


def _format_chunks(chunks: List[Dict[str, Any]]) -> str:
    if not chunks:
        return "[No chunks retrieved]"
    return "\n\n".join(
        f"[Chunk {i} | file={c['file']} | page={c['page']}]\n{c['text']}"
        for i, c in enumerate(chunks, start=1)
    )


def _resolve_course_topic(course: Any, hint: str, fallback: str) -> str:
    """Map free-text student notes to the closest syllabus topic so analytics stay clean."""
    topics = list(getattr(course, "topics", None) or [])
    h = (hint or "").strip().lower()
    if h and topics:
        def _tokens(text: str) -> set[str]:
            out = set()
            for raw in text.replace("&", " ").replace("-", " ").replace("/", " ").split():
                w = raw.strip(".,?!:;()[]\"'")
                if len(w) > 2:
                    out.add(w[:-1] if len(w) > 4 and w.endswith("s") else w)
            return out

        h_words = _tokens(h)
        best_topic = ""
        best_hits = 0
        for t in topics:
            t_low = t.lower()
            if t_low in h:
                return t
            hits = len(h_words & _tokens(t_low))
            if hits > best_hits:
                best_hits = hits
                best_topic = t
        if best_hits > 0:
            return best_topic
    return fallback


def _next_difficulty(current: str, score_pct: float) -> str:
    cur = current if current in _DIFFICULTIES else "beginner"
    idx = _DIFFICULTIES.index(cur)
    if score_pct >= 75.0 and idx < len(_DIFFICULTIES) - 1:
        return _DIFFICULTIES[idx + 1]
    if score_pct < 50.0 and idx > 0:
        return _DIFFICULTIES[idx - 1]
    return cur


def _record_attempt(
    *,
    user: TokenUser,
    course_id: str,
    kind: str,
    topic: str,
    score: float,
    max_score: float,
    difficulty: str = "beginner",
    details: Optional[Dict[str, Any]] = None,
) -> None:
    try:
        get_db().attempts.insert_one(
            {
                "attempt_id": f"att_{uuid.uuid4().hex[:8]}",
                "user_id": user.sub,
                "user_name": user.name,
                "user_email": user.email,
                "course_id": course_id,
                "kind": kind,
                "topic": topic or "general",
                "score": round(float(score), 2),
                "max_score": round(float(max_score), 2),
                "score_pct": round((float(score) / float(max_score) * 100.0) if max_score else 0.0, 1),
                "difficulty": difficulty,
                "details": details or {},
                "ts": datetime.now(timezone.utc).isoformat(),
                "epoch": time.time(),
            }
        )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Pydantic LLM Output Schemas
# ---------------------------------------------------------------------------
class ImageCheckLLM(BaseModel):
    task_name: str
    score: int = Field(ge=0, le=10)
    max_score: int = 10
    summary: str
    missed_items: List[str] = Field(default_factory=list)
    feedback: str
    sources: List[SourceRef] = Field(default_factory=list)
    extra: Dict[str, Any] = Field(default_factory=dict)


class SpokenScoreLLM(BaseModel):
    score: int = Field(ge=0, le=10)
    missing_points: List[str] = Field(default_factory=list)
    feedback: str
    follow_up_question: Optional[str] = None
    sources: List[SourceRef] = Field(default_factory=list)
    extra: Dict[str, Any] = Field(default_factory=dict)


class QuizQuestionLLM(BaseModel):
    id: str
    topic: str
    question: str
    options: List[str] = Field(min_length=4, max_length=4)
    correct_index: int = Field(ge=0, le=3)
    explanation: str
    source: SourceRef


class QuizSetLLM(BaseModel):
    difficulty: str
    questions: List[QuizQuestionLLM] = Field(min_length=5, max_length=10)


class VivaQuestionLLM(BaseModel):
    id: str
    topic: str
    question: str
    follow_up: str
    expected_points: List[str] = Field(default_factory=list)
    source: SourceRef


class VivaSetLLM(BaseModel):
    difficulty: str
    questions: List[VivaQuestionLLM] = Field(min_length=5, max_length=5)


class QuizGenerateRequest(BaseModel):
    course_id: str
    topic: str = ""
    difficulty: Literal["beginner", "intermediate", "exam"] = "beginner"
    num_questions: int = Field(default=5, ge=5, le=10)


class QuizSubmitRequest(BaseModel):
    course_id: str
    quiz_id: str
    answers: List[int] = Field(default_factory=list)


class VivaGenerateRequest(BaseModel):
    course_id: str
    topic: str = ""
    difficulty: Literal["beginner", "intermediate", "exam"] = "beginner"


class LessonCompleteRequest(BaseModel):
    course_id: str
    lesson_id: str
    topic: str


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------
@app.get("/health")
def health() -> Dict[str, Any]:
    mongo_ok = False
    try:
        get_db().command("ping")
        mongo_ok = True
    except Exception:
        pass
    return {
        "service": "practice",
        "status": "ok" if mongo_ok else "degraded",
        "mongo": mongo_ok,
        "whisper_model": get_settings().whisper_model,
    }


# ---------------------------------------------------------------------------
# 1. Image check (diagram / handwritten answer / screenshot / photo)
# ---------------------------------------------------------------------------
@app.post("/practice/image-check")
async def image_check(
    request: Request,
    course_id: str = Form(...),
    note: str = Form(""),
    file: UploadFile = File(...),
    user: TokenUser = Depends(get_current_user),
) -> Dict[str, Any]:
    start = time.monotonic()
    validate_course_id(course_id)
    ensure_course_access(user, course_id)
    course = get_course(course_id)
    if not course:
        raise HTTPException(status_code=404, detail=f"Course '{course_id}' not found")

    raw = await file.read()
    clean_name = validate_upload(
        filename=file.filename or "image.png",
        content_type=file.content_type or "",
        size_bytes=len(raw),
        allowed_extensions=ALLOWED_IMAGE_EXTENSIONS,
        allowed_mimes=ALLOWED_IMAGE_MIMES,
        max_mb=get_settings().max_upload_mb,
    )
    sanitized_note, _ = strip_prompt_injection(note)
    auth_header = request.headers.get("authorization", "")
    chunks = _retrieve_via_rag(course.id, sanitized_note or (course.topics[0] if course.topics else course.title), auth_header, 5)
    notice = course.effective_notice()

    tpl, _ = load_prompt("image_check")
    prompt = render_prompt(
        tpl,
        {
            "course_title": course.title,
            "course_id": course.id,
            "task_name": course.tasks.image.name,
            "extra_fields": ", ".join(course.tasks.image.extra_fields) or "none",
            "persona": course.persona,
            "notice": notice or "",
            "student_note": sanitized_note or f"Uploaded image: {clean_name}",
            "chunks": _format_chunks(chunks),
        },
    )

    try:
        llm_res = generate_structured(
            course_id=course.id,
            task=course.tasks.image.name,
            prompt=prompt,
            schema=ImageCheckLLM,
            image_bytes=raw,
            image_mime=(file.content_type or "image/png").split(";")[0].strip(),
            user_id=user.sub,
        )
        out: ImageCheckLLM = llm_res.data
        _record_attempt(
            user=user,
            course_id=course.id,
            kind="image_check",
            topic=_resolve_course_topic(course, sanitized_note, "Diagram Review"),
            score=out.score,
            max_score=out.max_score,
            details={"filename": clean_name, "note": sanitized_note[:120], "missed_items": out.missed_items},
        )
        return build_envelope(
            course_id=course.id,
            task=course.tasks.image.name,
            modality="image",
            result=out.model_dump(),
            sources=out.sources,
            notice=notice,
            provider=llm_res.provider,
            model_name=llm_res.model,
            mode=llm_res.mode,
            latency_ms=llm_res.latency_ms,
            tokens_in=llm_res.tokens_in,
            tokens_out=llm_res.tokens_out,
        )
    except Exception as exc:
        return build_envelope(
            course_id=course.id,
            task=course.tasks.image.name,
            modality="image",
            result={
                "task_name": course.tasks.image.name,
                "score": 0,
                "max_score": 10,
                "summary": f"Image '{clean_name}' received and passed safety validation.",
                "missed_items": ["Vision model unavailable offline; please retry when online or pull Ollama llava model."],
                "feedback": "Ensure GEMINI_API_KEY is configured for cloud vision or pull llava:7b in Ollama.",
                "extra": {f: "pending_vision_model" for f in course.tasks.image.extra_fields},
            },
            sources=[SourceRef(file=c["file"], page=c["page"]) for c in chunks[:2]],
            notice=notice,
            provider="fallback",
            model_name="none",
            mode="offline",
            latency_ms=int((time.monotonic() - start) * 1000),
            error=str(exc)[:220],
        )


# ---------------------------------------------------------------------------
# 2. STT helper (used by Raise Hand + Spoken Answer)
# ---------------------------------------------------------------------------
@app.post("/practice/stt")
async def speech_to_text(
    file: UploadFile = File(...),
    _user: TokenUser = Depends(get_current_user),
) -> Dict[str, Any]:
    raw = await file.read()
    clean_name = validate_upload(
        filename=file.filename or "audio.webm",
        content_type=file.content_type or "",
        size_bytes=len(raw),
        allowed_extensions=ALLOWED_AUDIO_EXTENSIONS,
        allowed_mimes=ALLOWED_AUDIO_MIMES,
        max_mb=get_settings().max_upload_mb,
    )
    suffix = Path(clean_name).suffix.lower() or ".webm"
    start = time.monotonic()
    try:
        transcript = _transcribe_audio_bytes(raw, suffix=suffix)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"STT engine unavailable: {str(exc)[:180]}")
    return {
        "transcript": transcript,
        "latency_ms": int((time.monotonic() - start) * 1000),
        "model": get_settings().whisper_model,
    }


# ---------------------------------------------------------------------------
# 3. Spoken answer scoring (transcript + score/10 + missing_points + 1-line feedback)
# ---------------------------------------------------------------------------
@app.post("/practice/spoken-answer")
async def score_spoken_answer(
    request: Request,
    course_id: str = Form(...),
    question: str = Form(...),
    transcript_override: str = Form(""),
    topic: str = Form(""),
    file: Optional[UploadFile] = File(None),
    user: TokenUser = Depends(get_current_user),
) -> Dict[str, Any]:
    start = time.monotonic()
    validate_course_id(course_id)
    ensure_course_access(user, course_id)
    course = get_course(course_id)
    if not course:
        raise HTTPException(status_code=404, detail=f"Course '{course_id}' not found")

    transcript = transcript_override.strip()
    if file is not None:
        raw = await file.read()
        if raw:
            clean_name = validate_upload(
                filename=file.filename or "answer.webm",
                content_type=file.content_type or "",
                size_bytes=len(raw),
                allowed_extensions=ALLOWED_AUDIO_EXTENSIONS,
                allowed_mimes=ALLOWED_AUDIO_MIMES,
                max_mb=get_settings().max_upload_mb,
            )
            try:
                transcript = _transcribe_audio_bytes(raw, suffix=Path(clean_name).suffix.lower() or ".webm")
            except Exception as exc:
                if not transcript:
                    raise HTTPException(status_code=503, detail=f"Speech transcription failed: {str(exc)[:180]}")

    if not transcript:
        raise HTTPException(status_code=400, detail="Provide an audio recording or transcript.")

    transcript, _ = strip_prompt_injection(transcript)
    auth_header = request.headers.get("authorization", "")
    chunks = _retrieve_via_rag(course.id, question, auth_header, 5)
    notice = course.effective_notice()

    tpl, _ = load_prompt("score_spoken")
    prompt = render_prompt(
        tpl,
        {
            "course_title": course.title,
            "course_id": course.id,
            "task_name": course.tasks.audio.name,
            "extra_fields": ", ".join(course.tasks.audio.extra_fields) or "none",
            "persona": course.persona,
            "notice": notice or "",
            "question": question,
            "transcript": transcript,
            "chunks": _format_chunks(chunks),
        },
    )

    try:
        llm_res = generate_structured(
            course_id=course.id,
            task=course.tasks.audio.name,
            prompt=prompt,
            schema=SpokenScoreLLM,
            user_id=user.sub,
        )
        scored: SpokenScoreLLM = llm_res.data
        _record_attempt(
            user=user,
            course_id=course.id,
            kind="spoken_answer",
            topic=topic or question[:60],
            score=scored.score,
            max_score=10,
            details={"question": question, "transcript": transcript, "missing_points": scored.missing_points},
        )
        result_dict = scored.model_dump()
        result_dict["transcript"] = transcript
        return build_envelope(
            course_id=course.id,
            task=course.tasks.audio.name,
            modality="audio",
            result=result_dict,
            sources=scored.sources,
            notice=notice,
            provider=llm_res.provider,
            model_name=llm_res.model,
            mode=llm_res.mode,
            latency_ms=llm_res.latency_ms,
            tokens_in=llm_res.tokens_in,
            tokens_out=llm_res.tokens_out,
        )
    except Exception as exc:
        # Simple lexical fallback scoring against retrieved chunks
        ref_words = set(" ".join(c["text"].lower() for c in chunks).split())
        ans_words = [w.strip(".,?!;:").lower() for w in transcript.split() if len(w) > 3]
        hits = sum(1 for w in ans_words if w in ref_words)
        fallback_score = min(10, max(2, round((hits / max(1, len(ans_words))) * 10)))
        _record_attempt(
            user=user,
            course_id=course.id,
            kind="spoken_answer",
            topic=topic or question[:60],
            score=fallback_score,
            max_score=10,
            details={"question": question, "transcript": transcript, "fallback": True},
        )
        return build_envelope(
            course_id=course.id,
            task=course.tasks.audio.name,
            modality="audio",
            result={
                "transcript": transcript,
                "score": fallback_score,
                "missing_points": ["Review the cited course section to include exact terminology."],
                "feedback": "Good attempt; compare your key terms directly against the cited source.",
                "follow_up_question": "Can you give one example from the course notes?",
                "extra": {f: [] for f in course.tasks.audio.extra_fields},
            },
            sources=[SourceRef(file=c["file"], page=c["page"]) for c in chunks[:2]],
            notice=notice,
            provider="lexical-fallback",
            model_name="offline-scorer",
            mode="offline",
            latency_ms=int((time.monotonic() - start) * 1000),
            error=str(exc)[:180],
        )


# ---------------------------------------------------------------------------
# 4. Adaptive MCQ Quiz (5-10 questions with citations)
# ---------------------------------------------------------------------------
@app.post("/practice/quiz")
def generate_quiz(
    payload: QuizGenerateRequest,
    request: Request,
    user: TokenUser = Depends(get_current_user),
) -> Dict[str, Any]:
    start = time.monotonic()
    validate_course_id(payload.course_id)
    ensure_course_access(user, payload.course_id)
    course = get_course(payload.course_id)
    if not course:
        raise HTTPException(status_code=404, detail=f"Course '{payload.course_id}' not found")

    auth_header = request.headers.get("authorization", "")
    query = payload.topic.strip() or ", ".join(course.topics[:3]) or course.title
    chunks = _retrieve_via_rag(course.id, query, auth_header, 8)
    notice = course.effective_notice()

    tpl, _ = load_prompt("generate_quiz")
    prompt = render_prompt(
        tpl,
        {
            "course_title": course.title,
            "course_id": course.id,
            "difficulty": payload.difficulty,
            "num_questions": str(payload.num_questions),
            "topic": query,
            "chunks": _format_chunks(chunks),
        },
    )

    try:
        llm_res = generate_structured(
            course_id=course.id,
            task="generate_quiz",
            prompt=prompt,
            schema=QuizSetLLM,
            user_id=user.sub,
        )
        qset: QuizSetLLM = llm_res.data
        provider, model_name, mode_used = llm_res.provider, llm_res.model, llm_res.mode
        latency_ms, t_in, t_out = llm_res.latency_ms, llm_res.tokens_in, llm_res.tokens_out
        questions = [q.model_dump() for q in qset.questions[: payload.num_questions]]
    except Exception:
        # Grounded fallback MCQ set built from retrieved chunks
        c_list = chunks or [{"file": "course_notes.txt", "page": 1, "text": course.title}]
        questions = []
        for idx in range(payload.num_questions):
            c = c_list[idx % len(c_list)]
            questions.append(
                {
                    "id": f"q{idx + 1}",
                    "topic": payload.topic or (course.topics[idx % len(course.topics)] if course.topics else "core"),
                    "question": f"According to {c['file']} (page {c['page']}), which statement best matches this course note?",
                    "options": [
                        c["text"][:95].strip(),
                        "This concept is unrelated to the selected course.",
                        "No source material defines this topic.",
                        "The opposite rule applies in all cases.",
                    ],
                    "correct_index": 0,
                    "explanation": f"Directly supported by {c['file']}, page {c['page']}.",
                    "source": {"file": c["file"], "page": int(c["page"])},
                }
            )
        provider, model_name, mode_used = "extractive-fallback", "offline-quiz", "offline"
        latency_ms, t_in, t_out = int((time.monotonic() - start) * 1000), 0, 0

    quiz_id = f"quiz_{uuid.uuid4().hex[:8]}"
    quiz_label = payload.topic.strip() or f"{course.title} Quiz"
    get_db().quizzes.insert_one(
        {
            "quiz_id": quiz_id,
            "user_id": user.sub,
            "course_id": course.id,
            "topic": quiz_label,
            "difficulty": payload.difficulty,
            "questions": questions,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )

    # Strip correct_index before sending to student
    public_questions = [
        {k: v for k, v in q.items() if k != "correct_index"} for q in questions
    ]
    return build_envelope(
        course_id=course.id,
        task="generate_quiz",
        modality="quiz",
        result={
            "quiz_id": quiz_id,
            "difficulty": payload.difficulty,
            "questions": public_questions,
        },
        sources=[SourceRef(file=q["source"]["file"], page=q["source"]["page"]) for q in questions],
        notice=notice,
        provider=provider,
        model_name=model_name,
        mode=mode_used,
        latency_ms=latency_ms,
        tokens_in=t_in,
        tokens_out=t_out,
    )


@app.post("/practice/quiz/submit")
def submit_quiz(
    payload: QuizSubmitRequest,
    user: TokenUser = Depends(get_current_user),
) -> Dict[str, Any]:
    validate_course_id(payload.course_id)
    ensure_course_access(user, payload.course_id)
    db = get_db()
    quiz = db.quizzes.find_one({"quiz_id": payload.quiz_id, "course_id": payload.course_id})
    if not quiz:
        raise HTTPException(status_code=404, detail="Quiz not found")
    if quiz.get("user_id") != user.sub and user.role != "admin":
        raise HTTPException(status_code=403, detail="Cannot submit another student's quiz")

    questions = quiz.get("questions", [])
    correct = 0
    breakdown = []
    for idx, q in enumerate(questions):
        chosen = payload.answers[idx] if idx < len(payload.answers) else -1
        is_right = int(chosen) == int(q.get("correct_index", -2))
        if is_right:
            correct += 1
        breakdown.append(
            {
                "id": q["id"],
                "topic": q.get("topic", "general"),
                "chosen_index": chosen,
                "correct_index": q["correct_index"],
                "is_correct": is_right,
                "explanation": q.get("explanation", ""),
                "source": q.get("source"),
            }
        )

    total = len(questions)
    score_pct = round((correct / total * 100.0) if total else 0.0, 1)
    next_diff = _next_difficulty(quiz.get("difficulty", "beginner"), score_pct)
    _record_attempt(
        user=user,
        course_id=payload.course_id,
        kind="quiz",
        topic=quiz.get("topic", "general"),
        score=correct,
        max_score=total,
        difficulty=quiz.get("difficulty", "beginner"),
        details={"quiz_id": payload.quiz_id, "breakdown": breakdown, "next_difficulty": next_diff},
    )

    course = get_course(payload.course_id)
    return build_envelope(
        course_id=payload.course_id,
        task="submit_quiz",
        modality="quiz",
        result={
            "quiz_id": payload.quiz_id,
            "score": correct,
            "max_score": total,
            "score_pct": score_pct,
            "current_difficulty": quiz.get("difficulty", "beginner"),
            "next_difficulty": next_diff,
            "breakdown": breakdown,
        },
        notice=course.effective_notice() if course else None,
        provider="system",
        model_name="quiz-grader",
        mode="offline",
    )


# ---------------------------------------------------------------------------
# 5. Spoken Viva (5 questions + 1 follow-up each)
# ---------------------------------------------------------------------------
@app.post("/practice/viva")
def generate_viva(
    payload: VivaGenerateRequest,
    request: Request,
    user: TokenUser = Depends(get_current_user),
) -> Dict[str, Any]:
    start = time.monotonic()
    validate_course_id(payload.course_id)
    ensure_course_access(user, payload.course_id)
    course = get_course(payload.course_id)
    if not course:
        raise HTTPException(status_code=404, detail=f"Course '{payload.course_id}' not found")

    auth_header = request.headers.get("authorization", "")
    query = payload.topic.strip() or ", ".join(course.topics[:3]) or course.title
    chunks = _retrieve_via_rag(course.id, query, auth_header, 8)
    notice = course.effective_notice()

    tpl, _ = load_prompt("generate_viva")
    prompt = render_prompt(
        tpl,
        {
            "course_title": course.title,
            "course_id": course.id,
            "persona": course.persona,
            "difficulty": payload.difficulty,
            "topic": query,
            "chunks": _format_chunks(chunks),
        },
    )
    try:
        llm_res = generate_structured(
            course_id=course.id,
            task="generate_viva",
            prompt=prompt,
            schema=VivaSetLLM,
            user_id=user.sub,
        )
        vset: VivaSetLLM = llm_res.data
        questions = [q.model_dump() for q in vset.questions]
        provider, model_name, mode_used = llm_res.provider, llm_res.model, llm_res.mode
        latency_ms, t_in, t_out = llm_res.latency_ms, llm_res.tokens_in, llm_res.tokens_out
    except Exception:
        c_list = chunks or [{"file": "course_notes.txt", "page": 1, "text": course.title}]
        topics = course.topics or [course.title]
        questions = [
            {
                "id": f"v{idx + 1}",
                "topic": topics[idx % len(topics)],
                "question": f"Explain the core idea of {topics[idx % len(topics)]} in your own words.",
                "follow_up": "Can you give a concrete example or rule from the course notes?",
                "expected_points": [c_list[idx % len(c_list)]["text"][:80]],
                "source": {"file": c_list[idx % len(c_list)]["file"], "page": int(c_list[idx % len(c_list)]["page"])},
            }
            for idx in range(5)
        ]
        provider, model_name, mode_used = "extractive-fallback", "offline-viva", "offline"
        latency_ms, t_in, t_out = int((time.monotonic() - start) * 1000), 0, 0

    return build_envelope(
        course_id=course.id,
        task="generate_viva",
        modality="viva",
        result={"difficulty": payload.difficulty, "questions": questions},
        sources=[SourceRef(file=q["source"]["file"], page=q["source"]["page"]) for q in questions],
        notice=notice,
        provider=provider,
        model_name=model_name,
        mode=mode_used,
        latency_ms=latency_ms,
        tokens_in=t_in,
        tokens_out=t_out,
    )


# ---------------------------------------------------------------------------
# 6. Progress tracking (student own report + faculty class view)
# ---------------------------------------------------------------------------
@app.post("/practice/lessons/complete")
def mark_lesson_complete(
    payload: LessonCompleteRequest,
    user: TokenUser = Depends(get_current_user),
) -> Dict[str, Any]:
    validate_course_id(payload.course_id)
    ensure_course_access(user, payload.course_id)
    get_db().completions.update_one(
        {"user_id": user.sub, "course_id": payload.course_id, "lesson_id": payload.lesson_id},
        {
            "$set": {
                "user_id": user.sub,
                "user_name": user.name,
                "course_id": payload.course_id,
                "lesson_id": payload.lesson_id,
                "topic": payload.topic,
                "completed_at": datetime.now(timezone.utc).isoformat(),
            }
        },
        upsert=True,
    )
    return {"status": "recorded", "lesson_id": payload.lesson_id}


def _build_progress_report(course_id: str, user_id: str) -> Dict[str, Any]:
    course = get_course(course_id)
    db = get_db()
    attempts = list(
        db.attempts.find({"user_id": user_id, "course_id": course_id}, {"_id": 0}).sort("epoch", 1)
    )
    completions = list(
        db.completions.find({"user_id": user_id, "course_id": course_id}, {"_id": 0})
    )

    score_trend = [
        {
            "ts": a["ts"],
            "kind": a["kind"],
            "topic": a["topic"],
            "score_pct": a["score_pct"],
            "difficulty": a.get("difficulty", "beginner"),
        }
        for a in attempts
    ]
    topic_scores: Dict[str, List[float]] = defaultdict(list)
    for a in attempts:
        topic_scores[a.get("topic", "general")].append(float(a.get("score_pct", 0.0)))

    strong_topics = sorted(
        [t for t, vals in topic_scores.items() if (sum(vals) / len(vals)) >= 70.0]
    )
    weak_topics = sorted(
        topic_scores.keys(),
        key=lambda t: sum(topic_scores[t]) / len(topic_scores[t]),
    )
    weak_topics = [t for t in weak_topics if (sum(topic_scores[t]) / len(topic_scores[t])) < 70.0]

    course_topics = course.topics if course else []
    actionable_weak = [
        t for t in weak_topics
        if t.lower() not in ("general", "diagram review", "viva") and (not course_topics or t in course_topics)
    ]
    candidate_topics = list(dict.fromkeys(actionable_weak + course_topics))[:3]
    while len(candidate_topics) < 3:
        candidate_topics.append(f"{course.title if course else course_id} core review")

    next_steps = [
        f"Take a Teach mode lesson on '{t}' to strengthen mastery."
        for t in candidate_topics[:3]
    ]

    last_pct = attempts[-1]["score_pct"] if attempts else 0.0
    last_diff = attempts[-1].get("difficulty", "beginner") if attempts else "beginner"
    recommended_diff = _next_difficulty(last_diff, last_pct) if attempts else "beginner"

    return {
        "course_id": course_id,
        "user_id": user_id,
        "score_trend": score_trend,
        "strong_topics": strong_topics,
        "weak_topics": weak_topics,
        "lessons_completed": len(completions),
        "completed_lessons": completions,
        "total_attempts": len(attempts),
        "average_score_pct": round(
            sum(a["score_pct"] for a in attempts) / len(attempts), 1
        )
        if attempts
        else 0.0,
        "recommended_difficulty": recommended_diff,
        "next_steps": next_steps,
    }


@app.get("/practice/progress/{course_id}")
def student_progress(
    course_id: str,
    user: TokenUser = Depends(get_current_user),
) -> Dict[str, Any]:
    validate_course_id(course_id)
    ensure_course_access(user, course_id)
    return _build_progress_report(course_id, user.sub)


@app.get("/practice/faculty/courses/{course_id}/students/{student_id}/progress")
def faculty_student_progress(
    course_id: str,
    student_id: str,
    user: TokenUser = Depends(require_min_role("faculty", course_param="course_id")),
) -> Dict[str, Any]:
    """Allow Faculty (own courses) and Admin (all courses) to inspect an individual student's progress."""
    validate_course_id(course_id)
    ensure_course_access(user, course_id)
    return _build_progress_report(course_id, student_id)


@app.get("/practice/faculty/courses/{course_id}/progress")
def faculty_class_progress(
    course_id: str,
    user: TokenUser = Depends(require_min_role("faculty", course_param="course_id")),
) -> Dict[str, Any]:
    validate_course_id(course_id)
    ensure_course_access(user, course_id)
    db = get_db()

    attempts = list(db.attempts.find({"course_id": course_id}, {"_id": 0}))
    completions = list(db.completions.find({"course_id": course_id}, {"_id": 0}))

    students = set()
    topic_scores: Dict[str, List[float]] = defaultdict(list)
    per_student: Dict[str, Dict[str, Any]] = {}

    for a in attempts:
        uid = str(a.get("user_id", ""))
        students.add(uid)
        topic_scores[a.get("topic", "general")].append(float(a.get("score_pct", 0.0)))
        bucket = per_student.setdefault(
            uid,
            {
                "user_id": uid,
                "user_name": a.get("user_name") or uid,
                "user_email": a.get("user_email") or "",
                "scores": [],
                "topics": defaultdict(list),
                "kind_counts": Counter(),
                "lessons_watched": 0,
                "last_activity_at": "",
            },
        )
        bucket["scores"].append(float(a.get("score_pct", 0.0)))
        bucket["topics"][a.get("topic", "general")].append(float(a.get("score_pct", 0.0)))
        bucket["kind_counts"][str(a.get("kind", "other"))] += 1
        ts = str(a.get("ts") or "")
        if ts > bucket["last_activity_at"]:
            bucket["last_activity_at"] = ts

    for c in completions:
        uid = str(c.get("user_id", ""))
        students.add(uid)
        bucket = per_student.setdefault(
            uid,
            {
                "user_id": uid,
                "user_name": c.get("user_name") or uid,
                "user_email": "",
                "scores": [],
                "topics": defaultdict(list),
                "kind_counts": Counter(),
                "lessons_watched": 0,
                "last_activity_at": "",
            },
        )
        bucket["lessons_watched"] += 1
        ts = str(c.get("completed_at") or "")
        if ts > bucket["last_activity_at"]:
            bucket["last_activity_at"] = ts

    weak_sorted = sorted(
        [
            {"topic": t, "average_score_pct": round(sum(vals) / len(vals), 1), "attempts": len(vals)}
            for t, vals in topic_scores.items()
        ],
        key=lambda x: x["average_score_pct"],
    )

    student_breakdown = []
    for s in per_student.values():
        avg = round(sum(s["scores"]) / len(s["scores"]), 1) if s["scores"] else 0.0
        weak_topic = "-"
        if s["topics"]:
            weak_topic = min(s["topics"].keys(), key=lambda t: sum(s["topics"][t]) / len(s["topics"][t]))
        student_breakdown.append(
            {
                "user_id": s["user_id"],
                "user_name": s["user_name"],
                "user_email": s["user_email"],
                "attempts": len(s["scores"]),
                "kind_counts": dict(s["kind_counts"]),
                "lessons_watched": s["lessons_watched"],
                "average_score_pct": avg,
                "weakest_topic": weak_topic,
                "last_activity_at": s["last_activity_at"] or None,
            }
        )
    student_breakdown.sort(key=lambda x: x["average_score_pct"])

    return {
        "course_id": course_id,
        "students": len(students),
        "lessons_watched": len(completions),
        "attempts": len(attempts),
        "average_score_pct": round(
            sum(a["score_pct"] for a in attempts) / len(attempts), 1
        )
        if attempts
        else 0.0,
        "weakest_topics": weak_sorted[:3],
        "student_breakdown": student_breakdown,
    }


@app.get("/practice/faculty/overview")
def faculty_overview(
    user: TokenUser = Depends(require_min_role("faculty")),
) -> Dict[str, Any]:
    """Cross-course class analytics summary for Admin (all courses) or Faculty (own courses)."""
    from shared.course_loader import list_courses

    packs = [
        p
        for p in list_courses()
        if is_admin(user) or "*" in user.courses or p.id in user.courses
    ]
    rows = []
    for p in packs:
        stats = faculty_class_progress(p.id, user=user)
        stats["course_title"] = p.title
        stats["cluster"] = p.cluster
        rows.append(stats)
    return {"courses": rows}
