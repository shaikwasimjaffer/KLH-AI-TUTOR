from __future__ import annotations

import asyncio
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

import httpx
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, status
from pydantic import BaseModel, Field

from services.teach.pptx_builder import build_lesson_pptx
from shared.auth_deps import (
    TokenUser,
    ensure_can_override,
    ensure_course_access,
    get_current_user,
    is_admin,
    require_min_role,
    role_priority,
)
from shared.config import get_settings
from shared.course_loader import CoursePack, get_course, validate_course_id
from shared.envelope import SourceRef, build_envelope
from shared.llm_router import generate_structured
from shared.prompts import load_prompt, render_prompt

app = FastAPI(title="KLH-AI Tutor Teach Mode Service", version="1.0.0")

_mongo_client: Any = None


def get_db():
    global _mongo_client
    from pymongo import MongoClient

    s = get_settings()
    if _mongo_client is None:
        _mongo_client = MongoClient(s.mongo_uri, serverSelectionTimeoutMS=2500)
    return _mongo_client[s.mongo_db]


# ---------------------------------------------------------------------------
# Pydantic Schemas for Teach Mode (validated strictly!)
# ---------------------------------------------------------------------------
class OutlineSlide(BaseModel):
    n: int
    layout: str
    title: str


class LessonPlanLLM(BaseModel):
    topic: str
    objectives: List[str] = Field(min_length=1, max_length=5)
    outline: List[OutlineSlide] = Field(min_length=6, max_length=8)


class DeckBulletLLM(BaseModel):
    text: str = Field(min_length=2)
    narration: str = Field(min_length=10)
    source: SourceRef


class DeckSlideLLM(BaseModel):
    n: int
    layout: str
    title: str
    bullets: List[DeckBulletLLM] = Field(default_factory=list)
    check_question: Optional[str] = None


class QuickCheckQuestion(BaseModel):
    question: str
    expected_points: List[str] = Field(default_factory=list)
    source: SourceRef


class LessonDeckLLM(BaseModel):
    topic: str
    level: str = "beginner"
    objectives: List[str] = Field(min_length=1)
    slides: List[DeckSlideLLM] = Field(min_length=6, max_length=8)
    quick_check_questions: List[QuickCheckQuestion] = Field(default_factory=list)


class CreateLessonRequest(BaseModel):
    course_id: str
    topic: str = Field(min_length=2, max_length=200)
    level: Literal["beginner", "intermediate", "exam"] = "beginner"
    length_minutes: Literal[5, 10] = 5


class EditSlideRequest(BaseModel):
    title: Optional[str] = None
    bullets: List[Dict[str, Any]]
    check_question: Optional[str] = None


# ---------------------------------------------------------------------------
# Helpers: RAG fetch, Fact-checking, TTS fan-out
# ---------------------------------------------------------------------------
def _retrieve_via_rag(course_id: str, query: str, auth_header: str, top_k: int = 8) -> List[Dict[str, Any]]:
    s = get_settings()
    with httpx.Client(timeout=30.0) as client:
        resp = client.post(
            f"{s.rag_service_url}/rag/retrieve",
            headers={"Authorization": auth_header},
            json={"course_id": course_id, "query": query, "top_k": top_k},
        )
        resp.raise_for_status()
        return resp.json().get("chunks", [])


def _format_chunks(chunks: List[Dict[str, Any]]) -> str:
    return "\n\n".join(
        f"[Chunk {i} | file={c['file']} | page={c['page']}]\n{c['text']}"
        for i, c in enumerate(chunks, start=1)
    )


_WORD_RE = re.compile(r"[a-zA-Z0-9]{3,}")


def _fact_check_deck(deck: LessonDeckLLM, chunks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Drop any bullet whose source does not match retrieved chunks or lacks textual grounding."""
    valid_files = {c["file"] for c in chunks}
    combined_by_file: Dict[str, str] = {}
    for c in chunks:
        combined_by_file[c["file"]] = (combined_by_file.get(c["file"], "") + " " + c["text"]).lower()

    verified_slides: List[Dict[str, Any]] = []
    for slide in deck.slides:
        kept_bullets: List[Dict[str, Any]] = []
        for b in slide.bullets:
            # Always keep title/objectives intro bullets while keeping their source valid
            if b.source.file not in valid_files:
                if slide.layout in ("title", "objectives") and chunks:
                    b.source = SourceRef(file=chunks[0]["file"], page=chunks[0]["page"])
                else:
                    # Drop unsupported content bullet (Module 1 rule: never invent facts!)
                    continue
            else:
                if slide.layout not in ("title", "objectives"):
                    src_tokens = set(_WORD_RE.findall(combined_by_file.get(b.source.file, "")))
                    b_tokens = set(_WORD_RE.findall(b.text.lower()))
                    if b_tokens and len(b_tokens & src_tokens) == 0:
                        # No lexical grounding overlap with cited source -> drop!
                        continue
            kept_bullets.append(
                {
                    "text": b.text.strip(),
                    "narration": b.narration.strip(),
                    "source": {"file": b.source.file, "page": int(b.source.page)},
                    "audio": None,
                }
            )
        if not kept_bullets and chunks:
            # Guarantee every slide stays non-empty using grounded fallback text from top chunk
            top = chunks[0]
            kept_bullets.append(
                {
                    "text": slide.title,
                    "narration": f"Let us review {slide.title}. {top['text'][:240]}",
                    "source": {"file": top["file"], "page": int(top["page"])},
                    "audio": None,
                }
            )
        verified_slides.append(
            {
                "n": int(slide.n),
                "layout": slide.layout,
                "title": slide.title,
                "bullets": kept_bullets,
                "check_question": slide.check_question,
            }
        )
    return verified_slides


def _build_extractive_deck_fallback(
    course: CoursePack, topic: str, level: str, chunks: List[Dict[str, Any]]
) -> Dict[str, Any]:
    """Deterministic grounded fallback deck if both Gemini & Ollama are unreachable."""
    c_list = chunks or [{"file": "course_notes.txt", "page": 1, "text": f"Overview of {topic}."}]
    def pick(idx: int) -> Dict[str, Any]:
        return c_list[idx % len(c_list)]

    def _clean_chunk_text(raw: str) -> str:
        text = (raw or "").replace("\n", " ").strip()
        if " | " not in text:
            return text
        pieces = []
        for part in text.split(" | "):
            if ":" in part:
                k, v = part.split(":", 1)
                if k.strip().lower() not in ("id", "page") and v.strip():
                    pieces.append(v.strip())
            elif part.strip():
                pieces.append(part.strip())
        return ". ".join(pieces) or text

    def bullet_from(chunk: Dict[str, Any], prefix: str = "") -> Dict[str, Any]:
        snippet = _clean_chunk_text(chunk["text"])
        short = (prefix + snippet[:78]).strip()
        narr = f"{prefix}{snippet[:260]}."
        return {
            "text": short,
            "narration": narr,
            "source": {"file": chunk["file"], "page": int(chunk["page"])},
            "audio": None,
        }

    slides = [
        {
            "n": 1,
            "layout": "title",
            "title": topic,
            "bullets": [bullet_from(pick(0), f"Welcome to {course.title}. ")],
            "check_question": None,
        },
        {
            "n": 2,
            "layout": "objectives",
            "title": "Learning Objectives",
            "bullets": [
                {
                    "text": f"Understand core concepts of {topic}",
                    "narration": f"In this lesson on {topic}, we will focus on the key concepts directly from your course notes.",
                    "source": {"file": pick(0)["file"], "page": int(pick(0)["page"])},
                    "audio": None,
                },
                {
                    "text": "Apply definitions to worked examples",
                    "narration": "We will walk through grounded examples and end with three quick check questions.",
                    "source": {"file": pick(1)["file"], "page": int(pick(1)["page"])},
                    "audio": None,
                },
            ],
            "check_question": None,
        },
        {
            "n": 3,
            "layout": "compare",
            "title": f"Core Concepts: {topic}",
            "bullets": [bullet_from(pick(0)), bullet_from(pick(1)), bullet_from(pick(2)), bullet_from(pick(3))],
            "check_question": None,
        },
        {
            "n": 4,
            "layout": "diagram",
            "title": "Step-by-Step Flow",
            "bullets": [bullet_from(pick(1)), bullet_from(pick(2)), bullet_from(pick(3))],
            "check_question": None,
        },
        {
            "n": 5,
            "layout": "worked_example",
            "title": "Worked Example",
            "bullets": [bullet_from(pick(2)), bullet_from(pick(4))],
            "check_question": None,
        },
        {
            "n": 6,
            "layout": "summary",
            "title": "Summary & Quick Check",
            "bullets": [bullet_from(pick(0), "Key takeaway: "), bullet_from(pick(1), "Remember: ")],
            "check_question": f"Can you summarize the main rule of {topic} from the course notes?",
        },
    ]
    return {
        "topic": topic,
        "level": level,
        "objectives": [f"Understand {topic}", "Apply key rules from course sources"],
        "slides": slides,
        "quick_check_questions": [
            {
                "question": f"What is the primary concept covered in {topic}?",
                "expected_points": [pick(0)["text"][:80]],
                "source": {"file": pick(0)["file"], "page": int(pick(0)["page"])},
            },
            {
                "question": f"Give one detail or rule mentioned in {pick(1)['file']}.",
                "expected_points": [pick(1)["text"][:80]],
                "source": {"file": pick(1)["file"], "page": int(pick(1)["page"])},
            },
            {
                "question": "How would you apply this concept in practice?",
                "expected_points": [pick(2)["text"][:80]],
                "source": {"file": pick(2)["file"], "page": int(pick(2)["page"])},
            },
        ],
    }


async def _synthesize_clip(
    client: httpx.AsyncClient,
    *,
    auth_header: str,
    course_id: str,
    lesson_id: str,
    clip_name: str,
    text: str,
    voice: str,
) -> Dict[str, Any]:
    s = get_settings()
    resp = await client.post(
        f"{s.tts_service_url}/tts/synthesize",
        headers={"Authorization": auth_header},
        json={
            "course_id": course_id,
            "lesson_id": lesson_id,
            "clip_name": clip_name,
            "text": text,
            "voice": voice,
        },
        timeout=60.0,
    )
    resp.raise_for_status()
    return resp.json()


async def _synthesize_all_slides(
    slides: List[Dict[str, Any]],
    *,
    auth_header: str,
    course_id: str,
    lesson_id: str,
    voice: str,
) -> tuple[float, str]:
    total_s = 0.0
    mode_seen = "online"
    sem = asyncio.Semaphore(4)  # Bounded concurrency across scaled TTS workers

    async with httpx.AsyncClient() as client:
        async def _job(slide_idx: int, bullet_idx: int, bullet: Dict[str, Any]):
            nonlocal total_s, mode_seen
            async with sem:
                clip_name = f"s{slides[slide_idx]['n']}b{bullet_idx + 1}"
                try:
                    res = await _synthesize_clip(
                        client,
                        auth_header=auth_header,
                        course_id=course_id,
                        lesson_id=lesson_id,
                        clip_name=clip_name,
                        text=bullet["narration"],
                        voice=voice,
                    )
                    bullet["audio"] = {"url": res["url"], "duration_s": float(res["duration_s"])}
                    total_s += float(res["duration_s"])
                    if res.get("mode") == "offline":
                        mode_seen = "offline"
                except Exception:
                    bullet["audio"] = {"url": "", "duration_s": 0.0}

        tasks = [
            _job(si, bi, b)
            for si, s in enumerate(slides)
            for bi, b in enumerate(s["bullets"])
        ]
        await asyncio.gather(*tasks)

    return round(total_s, 1), mode_seen


def _update_job(lesson_id: str, fields: Dict[str, Any]) -> None:
    try:
        get_db().lessons.update_one({"lesson_id": lesson_id}, {"$set": fields}, upsert=True)
    except Exception:
        pass


async def _run_lesson_pipeline(
    *,
    lesson_id: str,
    course: CoursePack,
    topic: str,
    level: str,
    length_minutes: int,
    auth_header: str,
    user_id: str,
) -> None:
    start = time.monotonic()
    notice = course.effective_notice()
    try:
        _update_job(lesson_id, {"stage": "retrieving_notes", "progress": 15, "status": "building"})
        chunks = await asyncio.to_thread(_retrieve_via_rag, course.id, topic, auth_header, 10)
        if not chunks:
            raise RuntimeError(
                f"No indexed course material found for '{course.id}'. Ingest sources first."
            )

        provider, model_name, mode_used = "system", "extractive", "offline"
        tokens_in, tokens_out = 0, 0
        slides: List[Dict[str, Any]] = []
        objectives: List[str] = []
        quick_checks: List[Dict[str, Any]] = []

        # Step 1: Plan
        _update_job(lesson_id, {"stage": "planning_lesson", "progress": 30})
        try:
            plan_tpl, _ = load_prompt("plan_lesson")
            plan_prompt = render_prompt(
                plan_tpl,
                {
                    "course_title": course.title,
                    "course_id": course.id,
                    "persona": course.persona,
                    "audience": course.audience,
                    "level": level,
                    "length_minutes": str(length_minutes),
                    "topic": topic,
                    "chunks": _format_chunks(chunks),
                },
            )
            plan_res = await asyncio.to_thread(
                generate_structured,
                course_id=course.id,
                task="plan_lesson",
                prompt=plan_prompt,
                schema=LessonPlanLLM,
                user_id=user_id,
            )
            plan_json = plan_res.data.model_dump_json(indent=2)
            provider, model_name, mode_used = plan_res.provider, plan_res.model, plan_res.mode
            tokens_in += plan_res.tokens_in
            tokens_out += plan_res.tokens_out

            # Step 2: Build deck JSON + fact-check
            _update_job(lesson_id, {"stage": "writing_slides", "progress": 50})
            deck_tpl, _ = load_prompt("build_deck")
            deck_prompt = render_prompt(
                deck_tpl,
                {
                    "course_title": course.title,
                    "course_id": course.id,
                    "persona": course.persona,
                    "audience": course.audience,
                    "level": level,
                    "notice": notice or "",
                    "plan_json": plan_json,
                    "chunks": _format_chunks(chunks),
                },
            )
            deck_res = await asyncio.to_thread(
                generate_structured,
                course_id=course.id,
                task="build_deck",
                prompt=deck_prompt,
                schema=LessonDeckLLM,
                user_id=user_id,
            )
            deck_obj: LessonDeckLLM = deck_res.data
            provider, model_name, mode_used = deck_res.provider, deck_res.model, deck_res.mode
            tokens_in += deck_res.tokens_in
            tokens_out += deck_res.tokens_out

            _update_job(lesson_id, {"stage": "checking_facts", "progress": 62})
            slides = _fact_check_deck(deck_obj, chunks)
            objectives = deck_obj.objectives
            quick_checks = [q.model_dump() for q in deck_obj.quick_check_questions[:3]]
        except Exception:
            # Grounded deterministic fallback so surprise course & offline demos never fail
            fb = _build_extractive_deck_fallback(course, topic, level, chunks)
            slides = fb["slides"]
            objectives = fb["objectives"]
            quick_checks = fb["quick_check_questions"]

        # Step 3: Build KLH 16:9 PowerPoint (.pptx)
        _update_job(lesson_id, {"stage": "building_pptx", "progress": 75})
        pptx_rel = f"/media/{lesson_id}/lesson.pptx"
        pptx_path = Path(get_settings().media_dir) / lesson_id / "lesson.pptx"
        lesson_doc: Dict[str, Any] = {
            "lesson_id": lesson_id,
            "course_id": course.id,
            "topic": topic,
            "level": level,
            "length_minutes": length_minutes,
            "objectives": objectives,
            "slides": slides,
            "quick_check_questions": quick_checks,
            "pptx_url": pptx_rel,
            "notice": notice,
            "status": "draft",
        }
        await asyncio.to_thread(build_lesson_pptx, lesson_doc, course.title, notice, pptx_path)

        # Step 4: Record voice-over per bullet via scalable TTS worker
        _update_job(lesson_id, {"stage": "recording_voice", "progress": 88})
        total_duration_s, tts_mode = await _synthesize_all_slides(
            slides,
            auth_header=auth_header,
            course_id=course.id,
            lesson_id=lesson_id,
            voice=course.teach.voice,
        )
        if tts_mode == "offline":
            mode_used = "offline"

        latency_ms = int((time.monotonic() - start) * 1000)
        lesson_doc.update(
            {
                "slides": slides,
                "total_duration_s": total_duration_s,
                "status": "draft",
                "stage": "ready",
                "progress": 100,
                "model": {"provider": provider, "name": model_name, "mode": mode_used},
                "metrics": {"latency_ms": latency_ms, "tokens_in": tokens_in, "tokens_out": tokens_out},
                "created_by": user_id,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "error": None,
            }
        )
        _update_job(lesson_id, lesson_doc)
    except Exception as exc:
        _update_job(
            lesson_id,
            {
                "status": "failed",
                "stage": "failed",
                "progress": 0,
                "error": str(exc)[:400],
            },
        )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@app.get("/health")
def health() -> Dict[str, Any]:
    mongo_ok = False
    try:
        get_db().command("ping")
        mongo_ok = True
    except Exception:
        pass
    return {"service": "teach", "status": "ok" if mongo_ok else "degraded", "mongo": mongo_ok}


@app.post("/teach/lessons")
async def create_lesson(
    payload: CreateLessonRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    user: TokenUser = Depends(get_current_user),
) -> Dict[str, Any]:
    validate_course_id(payload.course_id)
    ensure_course_access(user, payload.course_id)
    course = get_course(payload.course_id)
    if not course:
        raise HTTPException(status_code=404, detail=f"Course '{payload.course_id}' not found")

    # Instant replay cache: prioritize Admin-published official lessons over Faculty-published lessons!
    db = get_db()
    cached_cursor = (
        db.lessons.find(
            {
                "course_id": course.id,
                "topic": {"$regex": f"^{re.escape(payload.topic.strip())}$", "$options": "i"},
                "level": payload.level,
                "status": "published",
            },
            {"_id": 0},
        )
        .sort([("priority", -1), ("pinned", -1), ("published_at", -1)])
        .limit(1)
    )
    cached_list = list(cached_cursor)
    cached = cached_list[0] if cached_list else None
    if cached:
        return build_envelope(
            course_id=course.id,
            task="teach_lesson",
            modality="deck",
            result={**cached, "cache_hit": True},
            notice=course.effective_notice(),
            provider="cache",
            model_name="published-lesson",
            mode=cached.get("model", {}).get("mode", "online"),
        )

    slug = re.sub(r"[^a-z0-9]+", "-", payload.topic.lower()).strip("-")[:24] or "lesson"
    lesson_id = f"{course.id}-{slug}-{uuid.uuid4().hex[:6]}"
    initial = {
        "lesson_id": lesson_id,
        "course_id": course.id,
        "topic": payload.topic.strip(),
        "level": payload.level,
        "length_minutes": payload.length_minutes,
        "status": "building",
        "stage": "queued",
        "progress": 5,
        "notice": course.effective_notice(),
        "created_by": user.sub,
        "created_by_name": user.name,
        "created_by_email": user.email,
        "created_by_role": user.role,
        "priority": role_priority(user.role),
        "pinned": is_admin(user),
        "locked": is_admin(user),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    db.lessons.insert_one(dict(initial))

    auth_header = request.headers.get("authorization", "")
    background_tasks.add_task(
        _run_lesson_pipeline,
        lesson_id=lesson_id,
        course=course,
        topic=payload.topic.strip(),
        level=payload.level,
        length_minutes=payload.length_minutes,
        auth_header=auth_header,
        user_id=user.sub,
    )
    return build_envelope(
        course_id=course.id,
        task="teach_lesson",
        modality="deck",
        result=initial,
        notice=course.effective_notice(),
        provider="teach",
        model_name="pipeline",
        mode="online",
    )


@app.get("/teach/lessons")
def list_lessons(
    course_id: Optional[str] = None,
    include_student_drafts: bool = False,
    user: TokenUser = Depends(get_current_user),
) -> Dict[str, Any]:
    db = get_db()
    query: Dict[str, Any] = {}
    if course_id:
        validate_course_id(course_id)
        ensure_course_access(user, course_id)
        query["course_id"] = course_id
    elif not is_admin(user) and "*" not in user.courses:
        query["course_id"] = {"$in": user.courses}

    # Hierarchical visibility:
    # - Admin sees all lessons across all courses.
    # - Faculty sees published lessons + staff drafts in their courses (keeps personal student drafts out of studio).
    # - Students only see published lessons (Admin Official first, then Faculty) + their own drafts.
    if user.role == "student":
        query["$or"] = [{"status": "published"}, {"created_by": user.sub}]
    elif user.role == "faculty" and not include_student_drafts:
        query["$or"] = [
            {"status": "published"},
            {"created_by_role": {"$in": ["faculty", "admin"]}},
            {"created_by": user.sub},
        ]

    rows = list(
        db.lessons.find(query, {"_id": 0})
        .sort([("priority", -1), ("pinned", -1), ("published_at", -1), ("created_at", -1)])
        .limit(80)
    )
    return {"lessons": rows}


@app.get("/teach/lessons/{lesson_id}")
def get_lesson(lesson_id: str, user: TokenUser = Depends(get_current_user)) -> Dict[str, Any]:
    doc = get_db().lessons.find_one({"lesson_id": lesson_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Lesson not found")
    ensure_course_access(user, doc["course_id"])
    if user.role == "student" and doc.get("status") != "published" and doc.get("created_by") != user.sub:
        raise HTTPException(status_code=403, detail="Students cannot access another student's draft lesson")
    return doc


@app.put("/teach/lessons/{lesson_id}/slides/{slide_n}")
def edit_slide(
    lesson_id: str,
    slide_n: int,
    payload: EditSlideRequest,
    user: TokenUser = Depends(require_min_role("faculty")),
) -> Dict[str, Any]:
    db = get_db()
    doc = db.lessons.find_one({"lesson_id": lesson_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Lesson not found")
    ensure_course_access(user, doc["course_id"])
    ensure_can_override(
        user,
        doc.get("created_by_role") or "faculty",
        doc.get("created_by") or "",
        locked=bool(doc.get("locked", False)),
        resource_label="lesson",
    )

    slides = doc.get("slides", [])
    found = False
    for s in slides:
        if int(s.get("n", 0)) == slide_n:
            if payload.title is not None:
                s["title"] = payload.title.strip()
            s["bullets"] = payload.bullets
            if payload.check_question is not None:
                s["check_question"] = payload.check_question
            found = True
            break
    if not found:
        raise HTTPException(status_code=404, detail=f"Slide {slide_n} not found")

    course = get_course(doc["course_id"])
    pptx_path = Path(get_settings().media_dir) / lesson_id / "lesson.pptx"
    doc["slides"] = slides
    build_lesson_pptx(doc, course.title if course else doc["course_id"], doc.get("notice"), pptx_path)
    now = datetime.now(timezone.utc).isoformat()
    db.lessons.update_one({"lesson_id": lesson_id}, {"$set": {"slides": slides, "updated_at": now}})
    doc["updated_at"] = now
    return doc


@app.post("/teach/lessons/{lesson_id}/slides/{slide_n}/regenerate-audio")
async def regenerate_slide_audio(
    lesson_id: str,
    slide_n: int,
    request: Request,
    user: TokenUser = Depends(require_min_role("faculty")),
) -> Dict[str, Any]:
    db = get_db()
    doc = db.lessons.find_one({"lesson_id": lesson_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Lesson not found")
    ensure_course_access(user, doc["course_id"])
    ensure_can_override(
        user,
        doc.get("created_by_role") or "faculty",
        doc.get("created_by") or "",
        locked=bool(doc.get("locked", False)),
        resource_label="lesson",
    )

    course = get_course(doc["course_id"])
    voice = course.teach.voice if course else get_settings().tts_online_voice
    auth_header = request.headers.get("authorization", "")

    slides = doc.get("slides", [])
    target_slide = next((s for s in slides if int(s.get("n", 0)) == slide_n), None)
    if not target_slide:
        raise HTTPException(status_code=404, detail=f"Slide {slide_n} not found")

    async with httpx.AsyncClient() as client:
        for bi, b in enumerate(target_slide.get("bullets", [])):
            res = await _synthesize_clip(
                client,
                auth_header=auth_header,
                course_id=doc["course_id"],
                lesson_id=lesson_id,
                clip_name=f"s{slide_n}b{bi + 1}_r{int(time.time())}",
                text=b.get("narration", b.get("text", "")),
                voice=voice,
            )
            b["audio"] = {"url": res["url"], "duration_s": float(res["duration_s"])}

    total_s = round(
        sum(
            float((b.get("audio") or {}).get("duration_s", 0.0))
            for s in slides
            for b in s.get("bullets", [])
        ),
        1,
    )
    now = datetime.now(timezone.utc).isoformat()
    db.lessons.update_one(
        {"lesson_id": lesson_id},
        {"$set": {"slides": slides, "total_duration_s": total_s, "updated_at": now}},
    )
    doc["slides"] = slides
    doc["total_duration_s"] = total_s
    doc["updated_at"] = now
    return doc


@app.post("/teach/lessons/{lesson_id}/publish")
def publish_lesson(
    lesson_id: str,
    user: TokenUser = Depends(require_min_role("faculty")),
) -> Dict[str, Any]:
    db = get_db()
    doc = db.lessons.find_one({"lesson_id": lesson_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Lesson not found")
    ensure_course_access(user, doc["course_id"])
    ensure_can_override(
        user,
        doc.get("created_by_role") or "faculty",
        doc.get("created_by") or "",
        locked=bool(doc.get("locked", False)),
        resource_label="lesson",
    )
    if doc.get("status") in ("building", "failed") or not doc.get("slides"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only completed lessons with slides can be published",
        )

    now = datetime.now(timezone.utc).isoformat()
    new_prio = max(int(doc.get("priority") or 0), role_priority(user.role))
    new_pinned = bool(doc.get("pinned", False)) or is_admin(user)
    updates = {
        "status": "published",
        "published_by": user.email,
        "published_by_name": user.name,
        "published_by_role": user.role,
        "published_at": now,
        "priority": new_prio,
        "pinned": new_pinned,
    }
    if is_admin(user):
        updates["locked"] = True
    db.lessons.update_one({"lesson_id": lesson_id}, {"$set": updates})
    doc.update(updates)
    return doc


@app.post("/teach/lessons/{lesson_id}/unpublish")
def unpublish_lesson(
    lesson_id: str,
    user: TokenUser = Depends(require_min_role("faculty")),
) -> Dict[str, Any]:
    db = get_db()
    doc = db.lessons.find_one({"lesson_id": lesson_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Lesson not found")
    ensure_course_access(user, doc["course_id"])
    ensure_can_override(
        user,
        doc.get("created_by_role") or "faculty",
        doc.get("created_by") or "",
        locked=bool(doc.get("locked", False)),
        resource_label="lesson",
    )
    now = datetime.now(timezone.utc).isoformat()
    updates = {
        "status": "draft",
        "updated_at": now,
    }
    if is_admin(user):
        updates["locked"] = False
    db.lessons.update_one({"lesson_id": lesson_id}, {"$set": updates})
    doc.update(updates)
    return doc


@app.delete("/teach/lessons/{lesson_id}")
def delete_lesson(
    lesson_id: str,
    user: TokenUser = Depends(require_min_role("faculty")),
) -> Dict[str, Any]:
    import shutil

    db = get_db()
    doc = db.lessons.find_one({"lesson_id": lesson_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Lesson not found")
    ensure_course_access(user, doc["course_id"])
    ensure_can_override(
        user,
        doc.get("created_by_role") or "faculty",
        doc.get("created_by") or "",
        locked=bool(doc.get("locked", False)),
        resource_label="lesson",
    )
    db.lessons.delete_one({"lesson_id": lesson_id})
    media_dir = Path(get_settings().media_dir).resolve() / lesson_id
    if str(media_dir).startswith(str(Path(get_settings().media_dir).resolve())) and media_dir.is_dir():
        shutil.rmtree(media_dir, ignore_errors=True)
    return {"deleted": True, "lesson_id": lesson_id}
