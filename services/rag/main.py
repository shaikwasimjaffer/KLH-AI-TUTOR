from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup
from fastapi import Depends, FastAPI, HTTPException, Request, status
from pydantic import BaseModel, Field
from pymongo import MongoClient

from shared.auth_deps import TokenUser, ensure_course_access, get_current_user, require_roles
from shared.config import get_settings
from shared.course_loader import CoursePack, get_course, list_courses, validate_course_id
from shared.envelope import SourceRef, build_envelope
from shared.guardrails import check_query_safety, strip_prompt_injection
from shared.llm_router import generate_structured
from shared.prompts import load_prompt, render_prompt

app = FastAPI(title="KLH-AI Tutor RAG Service", version="1.0.0")

_mongo_client: Optional[MongoClient] = None
_embedder = None


def get_db():
    global _mongo_client
    s = get_settings()
    if _mongo_client is None:
        _mongo_client = MongoClient(s.mongo_uri, serverSelectionTimeoutMS=2500)
    return _mongo_client[s.mongo_db]


def _get_embedder():
    global _embedder
    if _embedder is None:
        from sentence_transformers import SentenceTransformer

        _embedder = SentenceTransformer(get_settings().embedding_model)
    return _embedder


def embed_texts(texts: List[str]) -> List[List[float]]:
    if not texts:
        return []
    model = _get_embedder()
    vectors = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
    return [v.tolist() for v in vectors]


def _collection_name(course_id: str) -> str:
    # Chroma collection names must be alphanumeric/underscore/hyphen, 3-63 chars
    safe = re.sub(r"[^a-zA-Z0-9_-]", "_", f"course_{course_id}")
    if len(safe) > 63:
        digest = hashlib.sha1(course_id.encode("utf-8")).hexdigest()[:8]
        safe = f"{safe[:54]}_{digest}"
    return safe


def _get_chroma_client():
    import chromadb

    parsed = urlparse(get_settings().chroma_url)
    host = parsed.hostname or "chromadb"
    port = parsed.port or 8000
    ssl = parsed.scheme == "https"
    return chromadb.HttpClient(host=host, port=port, ssl=ssl)


# ---------------------------------------------------------------------------
# Multi-format Source Extraction & Chunking (PDF, HTML, CSV, JSON, TXT, MD)
# ---------------------------------------------------------------------------
_PAGE_MARKER_RE = re.compile(r"^---\s*PAGE\s+(\d+)\s*---$", re.IGNORECASE | re.MULTILINE)


def _split_page_markers(text: str) -> List[Tuple[int, str]]:
    matches = list(_PAGE_MARKER_RE.finditer(text))
    if not matches:
        return [(1, text)]
    pages: List[Tuple[int, str]] = []
    for idx, m in enumerate(matches):
        page_num = int(m.group(1))
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        if body:
            pages.append((page_num, body))
    return pages or [(1, text)]


def extract_pages(file_path: Path) -> List[Tuple[int, str]]:
    ext = file_path.suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(file_path))
        pages: List[Tuple[int, str]] = []
        for idx, page in enumerate(reader.pages, start=1):
            raw = page.extract_text() or ""
            cleaned, _ = strip_prompt_injection(raw)
            if cleaned.strip():
                pages.append((idx, cleaned.strip()))
        return pages

    raw_text = file_path.read_text(encoding="utf-8", errors="replace")
    raw_text, _ = strip_prompt_injection(raw_text)

    if ext in (".html", ".htm"):
        soup = BeautifulSoup(raw_text, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        text = soup.get_text(separator="\n")
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        return [(1, text)] if text else []

    if ext == ".csv":
        reader = csv.DictReader(io.StringIO(raw_text))
        rows = list(reader)
        pages = []
        for idx, row in enumerate(rows, start=1):
            try:
                page_no = int(row.get("page") or idx)
            except Exception:
                page_no = idx
            line = " | ".join(f"{k}: {v}" for k, v in row.items() if k != "page" and v)
            if line.strip():
                pages.append((page_no, line.strip()))
        return pages

    if ext == ".json":
        parsed = json.loads(raw_text)
        pages = []
        if isinstance(parsed, list):
            for idx, item in enumerate(parsed, start=1):
                if isinstance(item, dict):
                    page_no = int(item.get("page") or idx)
                    body = " | ".join(
                        f"{k}: {v}" for k, v in item.items() if k != "page" and v is not None
                    )
                else:
                    page_no = idx
                    body = str(item)
                if body.strip():
                    pages.append((page_no, body.strip()))
        elif isinstance(parsed, dict):
            pages.append((1, json.dumps(parsed, ensure_ascii=False)))
        return pages

    # .txt / .md (respect optional --- PAGE N --- markers)
    return _split_page_markers(raw_text)


def chunk_text(text: str, size_words: int, overlap_words: int) -> List[str]:
    words = text.split()
    if not words:
        return []
    if len(words) <= size_words:
        return [" ".join(words)]
    step = max(1, size_words - overlap_words)
    chunks: List[str] = []
    for start in range(0, len(words), step):
        piece = words[start : start + size_words]
        if piece:
            chunks.append(" ".join(piece))
        if start + size_words >= len(words):
            break
    return chunks


# ---------------------------------------------------------------------------
# Retrieval helpers (strictly isolated per course collection!)
# ---------------------------------------------------------------------------
def retrieve_chunks(course_id: str, query: str, top_k: int = 5) -> List[Dict[str, Any]]:
    client = _get_chroma_client()
    cname = _collection_name(course_id)
    try:
        col = client.get_collection(name=cname)
    except Exception:
        return []
    if col.count() == 0:
        return []

    q_vec = embed_texts([query])[0]
    res = col.query(
        query_embeddings=[q_vec],
        n_results=min(top_k, col.count()),
        include=["documents", "metadatas", "distances"],
    )
    docs = (res.get("documents") or [[]])[0]
    metas = (res.get("metadatas") or [[]])[0]
    dists = (res.get("distances") or [[]])[0]

    chunks: List[Dict[str, Any]] = []
    for doc, meta, dist in zip(docs, metas, dists):
        # Chroma cosine distance is 0 (identical) .. 2 (opposite) -> similarity score ~ 1 - dist
        score = max(0.0, round(1.0 - float(dist), 4))
        chunks.append(
            {
                "file": str((meta or {}).get("file", "unknown")),
                "page": int((meta or {}).get("page", 1)),
                "course_id": str((meta or {}).get("course_id", course_id)),
                "score": score,
                "text": str(doc or ""),
            }
        )
    chunks.sort(key=lambda c: c["score"], reverse=True)
    return chunks


def _format_chunks_for_prompt(chunks: List[Dict[str, Any]]) -> str:
    blocks = []
    for idx, c in enumerate(chunks, start=1):
        blocks.append(
            f"[Chunk {idx} | file={c['file']} | page={c['page']} | score={c['score']}]\n{c['text']}"
        )
    return "\n\n".join(blocks)


def _suggest_nearest_topic(course: CoursePack, chunks: List[Dict[str, Any]]) -> str:
    if course.topics:
        return course.topics[0]
    if chunks:
        return Path(chunks[0]["file"]).stem.replace("_", " ").replace("-", " ")
    return "course overview"


_ORDINAL_TOPIC_PATTERNS: List[Tuple[str, int]] = [
    (r"\b(first|1st|starting|initial)\s+topic\b", 0),
    (r"\b(second|2nd)\s+topic\b", 1),
    (r"\b(third|3rd)\s+topic\b", 2),
    (r"\b(fourth|4th)\s+topic\b", 3),
    (r"\b(fifth|5th)\s+topic\b", 4),
    (r"\b(last|final)\s+topic\b", -1),
]

_COURSE_META_PATTERNS = (
    r"\b(what|which|list|show|give|tell)\b.*\btopics?\b",
    r"\ball\s+topics?\b",
    r"\bhow\s+many\s+topics?\b",
    r"\b(course\s+outline|syllabus|curriculum|course\s+overview)\b",
    r"\bwhat\s+is\s+this\s+course\s+about\b",
    r"\bwhat\s+(will|do)\s+i\s+learn\b",
    r"\btopics?\s+(in|of|covered|for)\s+this\b",
)


def _format_topic_list(topics: List[str]) -> str:
    return "\n".join(f"{idx}. {t}" for idx, t in enumerate(topics, start=1))


def _answer_course_meta_question(
    course: CoursePack, question: str
) -> Optional[Tuple[str, List[SourceRef]]]:
    """Answer syllabus/course-outline questions directly from course.yaml."""
    q = re.sub(r"\s+", " ", (question or "").strip().lower())
    topics = list(course.topics or [])
    if not q or not topics:
        return None

    ref = [SourceRef(file="course.yaml", page=1)]

    # Check explicit ordinal topic questions (e.g. "What is the first topic in this")
    for pattern, idx in _ORDINAL_TOPIC_PATTERNS:
        if re.search(pattern, q):
            if idx == -1:
                picked = topics[-1]
                pos_label = "last"
            elif idx < len(topics):
                picked = topics[idx]
                pos_label = ["first", "second", "third", "fourth", "fifth"][idx]
            else:
                return (
                    f"{course.title} covers {len(topics)} topics:\n{_format_topic_list(topics)}",
                    ref,
                )
            return (
                f"The {pos_label} topic in {course.title} is {picked}.\n\n"
                f"All topics in this course:\n{_format_topic_list(topics)}",
                ref,
            )

    # Check course overview / syllabus / full topic list questions
    if any(re.search(pat, q) for pat in _COURSE_META_PATTERNS):
        if re.search(r"\bhow\s+many\s+topics?\b", q):
            return (
                f"{course.title} covers {len(topics)} core topics:\n{_format_topic_list(topics)}",
                ref,
            )
        if re.search(r"\bwhat\s+is\s+this\s+course\s+about\b|\bcourse\s+overview\b", q):
            return (
                f"{course.title} is designed for {course.audience}. "
                f"It covers {len(topics)} core topics:\n{_format_topic_list(topics)}",
                ref,
            )
        return (
            f"Topics covered in {course.title}:\n{_format_topic_list(topics)}",
            ref,
        )

    return None


def _format_extractive_text(text: str) -> str:
    """Turn pipe-delimited CSV/JSON key-value chunks into clean readable prose."""
    cleaned = (text or "").strip()
    if " | " not in cleaned:
        return cleaned[:550]
    parts = [p.strip() for p in cleaned.split(" | ") if p.strip()]
    kv_pairs: List[Tuple[str, str]] = []
    for p in parts:
        if ":" not in p:
            return cleaned[:550]
        k, v = p.split(":", 1)
        k_clean = k.strip().replace("_", " ")
        v_clean = v.strip()
        if k_clean.lower() in ("id", "page") or not v_clean:
            continue
        kv_pairs.append((k_clean, v_clean))
    if not kv_pairs:
        return cleaned[:550]
    first_k, first_v = kv_pairs[0]
    rest = kv_pairs[1:]
    if not rest:
        return first_v
    sentences = []
    if first_k.lower() in ("topic", "name", "title", "concept", "term", "metric"):
        head = first_v
        if rest and rest[0][0].lower() in ("technique", "category", "type", "focus"):
            head = f"{head} ({rest[0][1]})"
            rest = rest[1:]
        sentences.append(head)
    else:
        sentences.append(f"{first_k.title()}: {first_v}")
    for k, v in rest:
        lead = k.capitalize()
        body = v if v.endswith((".", "!", "?")) else f"{v}."
        if k.lower() in ("how it works", "description", "summary", "definition", "explanation"):
            sentences.append(body)
        else:
            sentences.append(f"{lead}: {body}")
    return " ".join(sentences)[:600]


# ---------------------------------------------------------------------------
# Pydantic Schemas
# ---------------------------------------------------------------------------
class RetrieveRequest(BaseModel):
    course_id: str
    query: str = Field(min_length=1)
    top_k: int = Field(default=5, ge=1, le=20)


class AskRequest(BaseModel):
    course_id: str
    question: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=10)


class QALLMSchema(BaseModel):
    found: bool
    answer: str
    sources: List[SourceRef] = Field(default_factory=list)
    nearest_topic: Optional[str] = None
    extra: Dict[str, Any] = Field(default_factory=dict)
    see_professional_note: Optional[str] = None


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@app.get("/health")
def health() -> Dict[str, Any]:
    mongo_ok = False
    chroma_ok = False
    try:
        get_db().command("ping")
        mongo_ok = True
    except Exception:
        pass
    try:
        _get_chroma_client().heartbeat()
        chroma_ok = True
    except Exception:
        pass
    return {
        "service": "rag",
        "status": "ok" if (mongo_ok and chroma_ok) else "degraded",
        "mongo": mongo_ok,
        "chromadb": chroma_ok,
        "embedding_model": get_settings().embedding_model,
    }


@app.post("/rag/ingest/{course_id}")
def ingest_course(
    course_id: str,
    user: TokenUser = Depends(require_roles(["faculty", "admin"])),
) -> Dict[str, Any]:
    validate_course_id(course_id)
    ensure_course_access(user, course_id)
    course = get_course(course_id)
    if not course:
        raise HTTPException(status_code=404, detail=f"Course '{course_id}' not found")

    sources_dir = Path(course.path) / "sources"
    if not sources_dir.is_dir():
        raise HTTPException(status_code=400, detail=f"No sources/ directory for '{course_id}'")

    settings = get_settings()
    ids: List[str] = []
    documents: List[str] = []
    metadatas: List[Dict[str, Any]] = []
    files_indexed = 0

    for entry in sorted(sources_dir.rglob("*")):
        if not entry.is_file() or entry.name.startswith("."):
            continue
        rel_name = str(entry.relative_to(sources_dir)).replace("\\", "/")
        try:
            pages = extract_pages(entry)
        except Exception as exc:
            continue
        if not pages:
            continue
        files_indexed += 1
        for page_no, page_text in pages:
            for c_idx, chunk in enumerate(
                chunk_text(page_text, settings.chunk_size_words, settings.chunk_overlap_words)
            ):
                cid = hashlib.sha1(f"{course_id}:{rel_name}:{page_no}:{c_idx}".encode("utf-8")).hexdigest()
                ids.append(cid)
                documents.append(chunk)
                metadatas.append(
                    {
                        "course_id": course_id,
                        "file": rel_name,
                        "page": int(page_no),
                        "chunk_index": int(c_idx),
                    }
                )

    if not documents:
        raise HTTPException(status_code=400, detail="No readable content found in sources/")

    vectors = embed_texts(documents)
    chroma = _get_chroma_client()
    cname = _collection_name(course_id)
    try:
        chroma.delete_collection(name=cname)
    except Exception:
        pass
    col = chroma.create_collection(name=cname, metadata={"hnsw:space": "cosine"})
    # Insert in batches to stay well within Chroma request size limits
    batch = 64
    for i in range(0, len(ids), batch):
        col.add(
            ids=ids[i : i + batch],
            documents=documents[i : i + batch],
            embeddings=vectors[i : i + batch],
            metadatas=metadatas[i : i + batch],
        )

    # Mirror chunk metadata into MongoDB (Module 2 requirement p. 5)
    db = get_db()
    db.chunks.delete_many({"course_id": course_id})
    db.chunks.insert_many(
        [
            {
                "chunk_id": cid,
                "course_id": m["course_id"],
                "file": m["file"],
                "page": m["page"],
                "chunk_index": m["chunk_index"],
                "chars": len(doc),
            }
            for cid, m, doc in zip(ids, metadatas, documents)
        ]
    )

    return {
        "course_id": course_id,
        "collection": cname,
        "files_indexed": files_indexed,
        "chunks_indexed": len(documents),
    }


@app.post("/rag/retrieve")
def retrieve_endpoint(
    payload: RetrieveRequest,
    user: TokenUser = Depends(get_current_user),
) -> Dict[str, Any]:
    validate_course_id(payload.course_id)
    ensure_course_access(user, payload.course_id)
    chunks = retrieve_chunks(payload.course_id, payload.query, top_k=payload.top_k)
    return {"course_id": payload.course_id, "query": payload.query, "chunks": chunks}


@app.post("/rag/ask")
def ask_endpoint(
    payload: AskRequest,
    user: TokenUser = Depends(get_current_user),
) -> Dict[str, Any]:
    start = time.monotonic()
    validate_course_id(payload.course_id)
    ensure_course_access(user, payload.course_id)
    course = get_course(payload.course_id)
    if not course:
        raise HTTPException(status_code=404, detail=f"Course '{payload.course_id}' not found")

    notice = course.effective_notice()

    # Guardrail: block unsafe or secret-exfiltration questions
    safe, reason = check_query_safety(payload.question)
    if not safe:
        return build_envelope(
            course_id=course.id,
            task=course.tasks.text.name,
            modality="text",
            result={
                "found": False,
                "answer": reason,
                "retrieved_chunks": [],
                "nearest_topic": _suggest_nearest_topic(course, []),
                "extra": {},
            },
            sources=[],
            notice=notice,
            provider="guardrail",
            model_name="policy-filter",
            mode="offline",
            latency_ms=int((time.monotonic() - start) * 1000),
        )

    # Course outline / syllabus / ordinal-topic questions answered directly from course.yaml
    meta_ans = _answer_course_meta_question(course, payload.question)
    if meta_ans is not None:
        answer_text, meta_sources = meta_ans
        return build_envelope(
            course_id=course.id,
            task=course.tasks.text.name,
            modality="text",
            result={
                "found": True,
                "answer": answer_text,
                "retrieved_chunks": [],
                "nearest_topic": None,
                "extra": {},
            },
            sources=meta_sources,
            notice=notice,
            provider="course-metadata",
            model_name="course.yaml",
            mode="offline",
            latency_ms=int((time.monotonic() - start) * 1000),
        )

    chunks = retrieve_chunks(course.id, payload.question, top_k=payload.top_k)
    min_score = get_settings().rag_min_score
    if not chunks or chunks[0]["score"] < min_score:
        nearest = _suggest_nearest_topic(course, chunks)
        return build_envelope(
            course_id=course.id,
            task=course.tasks.text.name,
            modality="text",
            result={
                "found": False,
                "answer": (
                    f"Not found in this course's sources. "
                    f"Nearest topic covered in this course: {nearest}."
                ),
                "retrieved_chunks": chunks,
                "nearest_topic": nearest,
                "extra": {},
            },
            sources=[],
            notice=notice,
            provider="rag-grounding",
            model_name=get_settings().embedding_model,
            mode="offline",
            latency_ms=int((time.monotonic() - start) * 1000),
        )

    template, prompt_name = load_prompt("qa_answer")
    extra_hint = json.dumps({f: "..." for f in course.tasks.text.extra_fields})
    prompt = render_prompt(
        template,
        {
            "course_title": course.title,
            "course_id": course.id,
            "persona": course.persona,
            "audience": course.audience,
            "course_topics": ", ".join(course.topics) if course.topics else course.title,
            "refuse_when": course.refuse_when,
            "notice": notice or "",
            "question": payload.question,
            "chunks": _format_chunks_for_prompt(chunks),
            "extra_fields_hint": extra_hint,
        },
    )

    try:
        llm_res = generate_structured(
            course_id=course.id,
            task=course.tasks.text.name,
            prompt=prompt,
            schema=QALLMSchema,
            user_id=user.sub,
        )
        ans: QALLMSchema = llm_res.data
        answer_text = ans.answer
        if not ans.found:
            nearest = ans.nearest_topic or _suggest_nearest_topic(course, chunks)
            answer_text = (
                f"Not found in this course's sources. "
                f"Nearest topic covered in this course: {nearest}."
            )
            cited_sources: List[SourceRef] = []
        else:
            # Verify cited files exist in retrieved chunks (never hallucinate citations)
            valid_files = {c["file"] for c in chunks}
            cited_sources = [s for s in ans.sources if s.file in valid_files]
            if not cited_sources and chunks:
                cited_sources = [SourceRef(file=chunks[0]["file"], page=chunks[0]["page"])]
            nearest = ans.nearest_topic

        if notice and ans.see_professional_note and ans.see_professional_note.strip():
            answer_text = f"{answer_text}\n\nNote: {ans.see_professional_note.strip()}"

        return build_envelope(
            course_id=course.id,
            task=course.tasks.text.name,
            modality="text",
            result={
                "found": ans.found,
                "answer": answer_text,
                "retrieved_chunks": chunks,
                "nearest_topic": nearest,
                "extra": ans.extra,
                "prompt_version": prompt_name,
            },
            sources=cited_sources,
            notice=notice,
            provider=llm_res.provider,
            model_name=llm_res.model,
            mode=llm_res.mode,
            latency_ms=llm_res.latency_ms,
            tokens_in=llm_res.tokens_in,
            tokens_out=llm_res.tokens_out,
        )
    except Exception as exc:
        # Extractive offline fallback if both cloud & Ollama are momentarily unavailable
        top = chunks[0]
        return build_envelope(
            course_id=course.id,
            task=course.tasks.text.name,
            modality="text",
            result={
                "found": True,
                "answer": _format_extractive_text(top["text"]),
                "retrieved_chunks": chunks,
                "nearest_topic": None,
                "extra": {},
            },
            sources=[SourceRef(file=top["file"], page=top["page"])],
            notice=notice,
            provider="extractive-fallback",
            model_name=get_settings().embedding_model,
            mode="offline",
            latency_ms=int((time.monotonic() - start) * 1000),
            error=str(exc)[:240],
        )


@app.post("/rag/eval/{course_id}")
def run_course_eval(
    course_id: str,
    user: TokenUser = Depends(require_roles(["faculty", "admin"])),
) -> Dict[str, Any]:
    validate_course_id(course_id)
    ensure_course_access(user, course_id)
    course = get_course(course_id)
    if not course:
        raise HTTPException(status_code=404, detail=f"Course '{course_id}' not found")

    eval_path = Path(course.path) / "eval" / "questions.jsonl"
    try:
        eval_data = eval_path.read_bytes()
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"No eval/questions.jsonl for '{course_id}'")

    try:
        rows = [json.loads(line) for line in eval_data.decode("utf-8-sig").splitlines() if line.strip()]
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="eval/questions.jsonl must contain valid UTF-8 JSON Lines")

    if not rows:
        raise HTTPException(status_code=400, detail="eval/questions.jsonl is empty")

    hits = 0
    rr_sum = 0.0
    details: List[Dict[str, Any]] = []

    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or not all(
            isinstance(row.get(field), str) and row[field].strip()
            for field in ("question", "expected_file")
        ):
            raise HTTPException(status_code=400, detail=f"Evaluation row {index} needs question and expected_file text")
        q = str(row.get("question", ""))
        exp_file = str(row.get("expected_file", "")).strip()
        try:
            exp_page = int(row["expected_page"]) if row.get("expected_page") is not None else None
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"Evaluation row {index} has an invalid expected_page")
        chunks = retrieve_chunks(course.id, q, top_k=5)

        rank: Optional[int] = None
        for idx, c in enumerate(chunks, start=1):
            file_match = c["file"] == exp_file or Path(c["file"]).name == exp_file
            page_match = exp_page is None or int(c["page"]) == exp_page
            if file_match and page_match:
                rank = idx
                break
        # Keep file-level scoring for records that have synthetic chunk page numbers.
        if rank is None and Path(exp_file).suffix.lower() != ".pdf":
            for idx, c in enumerate(chunks, start=1):
                if c["file"] == exp_file or Path(c["file"]).name == exp_file:
                    rank = idx
                    break

        hit = rank is not None
        if hit:
            hits += 1
            rr_sum += 1.0 / rank
        details.append(
            {
                "question": q,
                "expected_file": exp_file,
                "expected_page": exp_page,
                "hit_at_5": hit,
                "rank": rank,
                "top_file": chunks[0]["file"] if chunks else None,
                "top_page": chunks[0]["page"] if chunks else None,
                "top_score": chunks[0]["score"] if chunks else 0.0,
            }
        )

    total = len(rows)
    hit_rate_5 = round(hits / total, 4)
    mrr = round(rr_sum / total, 4)
    report = {
        "course_id": course.id,
        "course_title": course.title,
        "num_questions": total,
        "hit_rate_at_5": hit_rate_5,
        "mrr": mrr,
        "details": details,
        "evaluated_at": time.time(),
        "input_digest": hashlib.sha256(eval_data).hexdigest(),
    }
    try:
        get_db().eval_reports.update_one(
            {"course_id": course.id}, {"$set": report}, upsert=True
        )
    except Exception:
        pass
    return report


@app.get("/rag/eval")
def list_eval_reports(user: TokenUser = Depends(require_roles(["faculty", "admin"]))) -> Dict[str, Any]:
    db = get_db()
    allowed = None if (user.role == "admin" or "*" in user.courses) else set(user.courses)
    courses = {course.id: course for course in list_courses() if allowed is None or course.id in allowed}
    reports = []
    for doc in db.eval_reports.find({}, {"_id": 0}).sort("course_id", 1):
        course = courses.get(doc["course_id"])
        if not course:
            continue
        eval_path = Path(course.path) / "eval" / "questions.jsonl"
        try:
            if "input_digest" in doc:
                current = hashlib.sha256(eval_path.read_bytes()).hexdigest() == doc["input_digest"]
            else:
                has_pdf_questions = any(
                    Path(row.get("expected_file") or "").suffix.lower() == ".pdf"
                    for row in doc.get("details", [])
                )
                current = not has_pdf_questions and eval_path.stat().st_mtime <= doc.get("evaluated_at", 0)
        except FileNotFoundError:
            continue
        if current:
            reports.append(doc)
    return {"reports": reports}
