from __future__ import annotations

import asyncio
import json
import mimetypes
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Dict, List, Optional

import httpx
import yaml
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, ValidationError

from shared.auth_deps import (
    TokenUser,
    ensure_can_override,
    ensure_course_access,
    get_current_user,
    is_admin,
    require_min_role,
    require_roles,
    role_priority,
)
from shared.config import get_settings
from shared.course_loader import CoursePack, get_course, list_courses, load_course_from_dir, validate_course_id
from shared.guardrails import (
    ALLOWED_SOURCE_EXTENSIONS,
    redact_secrets,
    safe_filename_rel,
    strip_prompt_injection,
    validate_upload,
)
from shared.llm_router import check_cloud_reachable
from shared.tracer import get_mongo_db, get_recent_traces, is_kill_switch_on, set_kill_switch

settings = get_settings()
app = FastAPI(title="KLH-AI Tutor API Gateway", version="1.0.0")

allow_wildcard = "*" in settings.cors_origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=not allow_wildcard,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Hop-by-hop headers not forwarded between proxy and upstream
_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
}


async def _proxy_request(
    request: Request,
    upstream_base: str,
    upstream_path: str,
    *,
    timeout_s: float = 120.0,
) -> Response:
    url = f"{upstream_base.rstrip('/')}{upstream_path}"
    headers = {k: v for k, v in request.headers.items() if k.lower() not in _HOP_HEADERS}
    if request.client and request.client.host:
        existing_xff = headers.get("x-forwarded-for") or headers.get("X-Forwarded-For")
        if existing_xff:
            headers["x-forwarded-for"] = f"{existing_xff}, {request.client.host}"
        else:
            headers["x-forwarded-for"] = request.client.host
        headers.setdefault("x-real-ip", request.client.host)
    body = await request.body()
    try:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            upstream = await client.request(
                method=request.method,
                url=url,
                params=request.query_params,
                headers=headers,
                content=body,
            )
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail="Upstream service timed out")
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Upstream service unavailable: {redact_secrets(str(exc))[:180]}",
        )

    response = Response(
        content=upstream.content,
        status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type"),
    )
    for k, v in upstream.headers.multi_items():
        if k.lower() not in _HOP_HEADERS and k.lower() != "content-type":
            response.headers.append(k, v)
    return response


async def _probe_health(name: str, url: str) -> Dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(url)
            ok = resp.status_code < 400
            detail: Any = None
            try:
                detail = resp.json()
            except Exception:
                detail = resp.text[:120]
            return {"service": name, "status": "ok" if ok else "degraded", "detail": detail}
    except Exception as exc:
        return {"service": name, "status": "down", "error": redact_secrets(str(exc))[:120]}


@app.get("/health")
@app.get("/api/health")
async def gateway_health() -> Dict[str, Any]:
    """Aggregated health endpoint reporting all microservices + cloud API reachability."""
    s = get_settings()
    checks = await asyncio.gather(
        _probe_health("auth", f"{s.auth_service_url}/health"),
        _probe_health("rag", f"{s.rag_service_url}/health"),
        _probe_health("teach", f"{s.teach_service_url}/health"),
        _probe_health("tts", f"{s.tts_service_url}/health"),
        _probe_health("practice", f"{s.practice_service_url}/health"),
        _probe_health("chromadb", f"{s.chroma_url}/api/v1/heartbeat"),
        _probe_health("ollama", f"{s.ollama_url}/api/tags"),
    )
    cloud = check_cloud_reachable()
    core_ok = all(c["status"] == "ok" for c in checks if c["service"] in {"auth", "rag", "teach", "tts", "practice"})
    return {
        "service": "gateway",
        "status": "ok" if core_ok else "degraded",
        "cloud": cloud,
        "mode": "online" if cloud["cloud_reachable"] else "offline",
        "offline_model": s.ollama_model,
        "services": {c["service"]: c for c in checks},
    }


# ---------------------------------------------------------------------------
# Public Auth routes (login, refresh, logout do not require an active access token)
# ---------------------------------------------------------------------------
@app.post("/api/auth/login")
async def login_proxy(request: Request) -> Response:
    return await _proxy_request(request, get_settings().auth_service_url, "/auth/login")


@app.post("/api/auth/refresh")
async def refresh_proxy(request: Request) -> Response:
    return await _proxy_request(request, get_settings().auth_service_url, "/auth/refresh")


@app.post("/api/auth/logout")
async def logout_proxy(request: Request) -> Response:
    return await _proxy_request(request, get_settings().auth_service_url, "/auth/logout")


@app.api_route("/api/auth/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def auth_proxy(
    path: str,
    request: Request,
    _user: TokenUser = Depends(get_current_user),
) -> Response:
    return await _proxy_request(request, get_settings().auth_service_url, f"/auth/{path}")


# ---------------------------------------------------------------------------
# Course catalog & hierarchical materials helpers (Admin > Faculty > Student)
# ---------------------------------------------------------------------------
_VALID_CATEGORIES = {
    "lecture_notes",
    "slides",
    "reference",
    "lab",
    "assignment",
    "syllabus",
}


def _pretty_title(filename: str) -> str:
    stem = Path(filename).stem.replace("_", " ").replace("-", " ").strip()
    return stem.title() if stem else filename


def _load_material_meta_map(course_id: str) -> Dict[str, Dict[str, Any]]:
    try:
        rows = get_mongo_db().course_materials.find({"course_id": course_id}, {"_id": 0})
        return {str(r["filename"]): r for r in rows if r.get("filename")}
    except Exception:
        return {}


def _get_course_lock_doc(course_id: str) -> Dict[str, Any]:
    try:
        return get_mongo_db().course_locks.find_one({"course_id": course_id}, {"_id": 0}) or {}
    except Exception:
        return {}


async def _trigger_rag_ingest(course_id: str, auth_header: str) -> Dict[str, Any]:
    if not auth_header:
        return {"indexed": False, "ingest_warning": "Missing auth header for automatic indexing"}
    s = get_settings()
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                f"{s.rag_service_url}/rag/ingest/{course_id}",
                headers={"Authorization": auth_header},
            )
            if resp.status_code < 400:
                data = resp.json()
                return {
                    "indexed": True,
                    "chunks_indexed": data.get("chunks_indexed", 0),
                    "files_indexed": data.get("files_indexed", 0),
                    "collection": data.get("collection"),
                }
            detail = resp.text[:180]
            try:
                detail = resp.json().get("detail", detail)
            except Exception:
                pass
            return {"indexed": False, "ingest_warning": str(detail)}
    except Exception as exc:
        return {"indexed": False, "ingest_warning": redact_secrets(str(exc))[:160]}


def _build_source_details(pack) -> tuple[List[Dict[str, Any]], int]:
    sources_dir = Path(pack.path) / "sources"
    meta_map = _load_material_meta_map(pack.id)
    details: List[Dict[str, Any]] = []
    total_bytes = 0
    if sources_dir.is_dir():
        root_resolved = sources_dir.resolve()
        for rel in pack.source_files:
            fp = (sources_dir / rel).resolve()
            if not (fp.is_file() and str(fp).startswith(str(root_resolved))):
                continue
            stat = fp.stat()
            sz = stat.st_size
            total_bytes += sz
            meta = meta_map.get(rel) or {}
            owner_role = str(meta.get("uploaded_by_role") or "system")
            prio = int(meta.get("priority") if meta.get("priority") is not None else max(role_priority(owner_role), 2))
            details.append(
                {
                    "name": rel,
                    "filename": rel,
                    "title": meta.get("title") or _pretty_title(rel),
                    "description": meta.get("description") or "",
                    "category": meta.get("category") or "reference",
                    "size_bytes": sz,
                    "uploaded_by": meta.get("uploaded_by") or "",
                    "uploaded_by_name": meta.get("uploaded_by_name") or ("Starter Pack" if owner_role == "system" else owner_role.title()),
                    "uploaded_by_role": owner_role,
                    "priority": prio,
                    "pinned": bool(meta.get("pinned", False)),
                    "locked": bool(meta.get("locked", False)),
                    "updated_at": meta.get("updated_at") or datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
                    "download_url": f"/api/courses/{pack.id}/sources/{rel}",
                }
            )
    details.sort(
        key=lambda item: (
            1 if item["pinned"] else 0,
            1 if item["locked"] else 0,
            item["priority"],
            item["updated_at"],
            item["name"].lower(),
        ),
        reverse=True,
    )
    return details, total_bytes


def _enrich_course_dict(pack) -> Dict[str, Any]:
    d = pack.model_dump()
    details, total_bytes = _build_source_details(pack)
    lock_doc = _get_course_lock_doc(pack.id)
    d["source_details"] = details
    d["total_source_bytes"] = total_bytes
    d["yaml_locked"] = bool(lock_doc.get("yaml_locked", False))
    d["yaml_locked_by"] = lock_doc.get("updated_by") or ""
    return d


@app.get("/api/courses")
async def get_courses(user: TokenUser = Depends(get_current_user)) -> Dict[str, Any]:
    packs = list_courses()
    visible = [
        _enrich_course_dict(p)
        for p in packs
        if is_admin(user) or "*" in user.courses or p.id in user.courses
    ]
    return {"courses": visible, "total_loaded": len(packs)}


@app.get("/api/courses/{course_id}")
async def get_single_course(
    course_id: str,
    user: TokenUser = Depends(get_current_user),
) -> Dict[str, Any]:
    validate_course_id(course_id)
    ensure_course_access(user, course_id)
    pack = get_course(course_id)
    if not pack:
        raise HTTPException(status_code=404, detail=f"Course '{course_id}' not found")
    return _enrich_course_dict(pack)


class KillSwitchRequest(BaseModel):
    force_offline: bool


class CourseYamlUpdateRequest(BaseModel):
    yaml_content: str = Field(min_length=10)


class CourseLockRequest(BaseModel):
    yaml_locked: bool


class SourceMetaUpdateRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=140)
    description: Optional[str] = Field(default=None, max_length=600)
    category: Optional[str] = None
    pinned: Optional[bool] = None
    locked: Optional[bool] = None


class NewCoursePackRequest(BaseModel):
    course_id: str = Field(min_length=3, max_length=80)
    yaml_content: str = Field(min_length=10)


@app.get("/api/courses/{course_id}/sources")
async def list_course_sources(
    course_id: str,
    user: TokenUser = Depends(get_current_user),
) -> Dict[str, Any]:
    """List all course materials for students, faculty, and admin (ordered Admin > Faculty > Starter)."""
    validate_course_id(course_id)
    ensure_course_access(user, course_id)
    pack = get_course(course_id)
    if not pack:
        raise HTTPException(status_code=404, detail=f"Course '{course_id}' not found")
    details, total_bytes = _build_source_details(pack)
    return {
        "course_id": course_id,
        "course_title": pack.title,
        "sources": details,
        "total_bytes": total_bytes,
    }


@app.get("/api/courses/{course_id}/sources/{filename:path}")
async def download_course_source(
    course_id: str,
    filename: str,
    user: TokenUser = Depends(get_current_user),
):
    """Allow enrolled students, faculty, and admin to view/download course materials."""
    validate_course_id(course_id)
    ensure_course_access(user, course_id)
    pack = get_course(course_id)
    if not pack:
        raise HTTPException(status_code=404, detail=f"Course '{course_id}' not found")
    sources_dir = (Path(pack.path) / "sources").resolve()
    rel = safe_filename_rel(filename)
    if not rel:
        raise HTTPException(status_code=400, detail="Invalid filename")
    target = (sources_dir / rel).resolve()
    if not str(target).startswith(str(sources_dir)) or not target.is_file():
        raise HTTPException(status_code=404, detail=f"Source file '{rel}' not found")
    mime, _ = mimetypes.guess_type(str(target))
    return FileResponse(
        path=str(target),
        filename=target.name,
        media_type=mime or "application/octet-stream",
    )


@app.post("/api/courses/{course_id}/sources")
async def upload_course_source(
    course_id: str,
    request: Request,
    file: UploadFile = File(...),
    title: str = Form(""),
    description: str = Form(""),
    category: str = Form("lecture_notes"),
    pinned: Optional[bool] = Form(None),
    locked: Optional[bool] = Form(None),
    auto_ingest: bool = Form(True),
    user: TokenUser = Depends(require_min_role("faculty", course_param="course_id")),
) -> Dict[str, Any]:
    validate_course_id(course_id)
    ensure_course_access(user, course_id)
    pack = get_course(course_id)
    if not pack:
        raise HTTPException(status_code=404, detail=f"Course '{course_id}' not found")
    raw = await file.read()
    clean_name = validate_upload(
        filename=file.filename or "source.txt",
        content_type=file.content_type or "",
        size_bytes=len(raw),
        allowed_extensions=ALLOWED_SOURCE_EXTENSIONS,
        allowed_mimes=None,
        max_mb=get_settings().max_source_upload_mb,
    )

    # Enforce hierarchy: faculty cannot overwrite an Admin-owned or locked material
    meta_map = _load_material_meta_map(course_id)
    existing = meta_map.get(clean_name)
    if existing:
        ensure_can_override(
            user,
            str(existing.get("uploaded_by_role") or "system"),
            str(existing.get("uploaded_by") or ""),
            locked=bool(existing.get("locked", False)),
            resource_label="course material",
        )

    # Only Admin can set pin/lock flags (default true for Admin uploads)
    effective_pinned = bool(pinned) if (is_admin(user) and pinned is not None) else is_admin(user)
    effective_locked = bool(locked) if (is_admin(user) and locked is not None) else is_admin(user)
    if not is_admin(user) and (pinned is True or locked is True):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can pin or lock course materials",
        )

    # Strip prompt injection immediately for plain-text uploads
    ext = Path(clean_name).suffix.lower()
    if ext in {".txt", ".md", ".csv", ".json", ".html", ".htm"}:
        decoded = raw.decode("utf-8", errors="replace")
        sanitized, removed = strip_prompt_injection(decoded)
        raw = sanitized.encode("utf-8")
    else:
        removed = 0

    target_dir = Path(pack.path) / "sources"
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / clean_name
    target_path.write_bytes(raw)

    clean_cat = category.strip().lower() if category and category.strip().lower() in _VALID_CATEGORIES else "lecture_notes"
    now = datetime.now(timezone.utc).isoformat()
    meta_doc = {
        "course_id": course_id,
        "filename": clean_name,
        "title": title.strip() or _pretty_title(clean_name),
        "description": description.strip()[:600],
        "category": clean_cat,
        "size_bytes": len(raw),
        "uploaded_by": user.sub,
        "uploaded_by_email": user.email,
        "uploaded_by_name": user.name,
        "uploaded_by_role": user.role,
        "priority": role_priority(user.role),
        "pinned": effective_pinned,
        "locked": effective_locked,
        "created_at": existing.get("created_at", now) if existing else now,
        "updated_at": now,
    }
    try:
        get_mongo_db().course_materials.update_one(
            {"course_id": course_id, "filename": clean_name},
            {"$set": meta_doc},
            upsert=True,
        )
    except Exception:
        pass

    ingest_info: Dict[str, Any] = {"indexed": False}
    if auto_ingest:
        ingest_info = await _trigger_rag_ingest(course_id, request.headers.get("authorization", ""))

    return {
        "course_id": course_id,
        "saved_as": clean_name,
        "title": meta_doc["title"],
        "category": meta_doc["category"],
        "uploaded_by_role": meta_doc["uploaded_by_role"],
        "priority": meta_doc["priority"],
        "pinned": meta_doc["pinned"],
        "locked": meta_doc["locked"],
        "size_bytes": len(raw),
        "injections_stripped": removed,
        "download_url": f"/api/courses/{course_id}/sources/{clean_name}",
        **ingest_info,
    }


@app.put("/api/courses/{course_id}/sources/{filename:path}/meta")
async def update_course_source_meta(
    course_id: str,
    filename: str,
    payload: SourceMetaUpdateRequest,
    user: TokenUser = Depends(require_min_role("faculty", course_param="course_id")),
) -> Dict[str, Any]:
    validate_course_id(course_id)
    ensure_course_access(user, course_id)
    pack = get_course(course_id)
    if not pack:
        raise HTTPException(status_code=404, detail=f"Course '{course_id}' not found")
    rel = safe_filename_rel(filename)
    sources_dir = (Path(pack.path) / "sources").resolve()
    target = (sources_dir / rel).resolve()
    if not rel or not str(target).startswith(str(sources_dir)) or not target.is_file():
        raise HTTPException(status_code=404, detail=f"Source file '{rel}' not found")

    existing = _load_material_meta_map(course_id).get(rel) or {}
    ensure_can_override(
        user,
        str(existing.get("uploaded_by_role") or "system"),
        str(existing.get("uploaded_by") or ""),
        locked=bool(existing.get("locked", False)),
        resource_label="course material",
    )

    if not is_admin(user) and (payload.pinned is not None or payload.locked is not None):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can change pin or lock status",
        )

    now = datetime.now(timezone.utc).isoformat()
    updates: Dict[str, Any] = {
        "course_id": course_id,
        "filename": rel,
        "size_bytes": target.stat().st_size,
        "updated_at": now,
    }
    if payload.title is not None:
        updates["title"] = payload.title.strip() or _pretty_title(rel)
    if payload.description is not None:
        updates["description"] = payload.description.strip()
    if payload.category is not None and payload.category.strip().lower() in _VALID_CATEGORIES:
        updates["category"] = payload.category.strip().lower()
    if is_admin(user) and payload.pinned is not None:
        updates["pinned"] = bool(payload.pinned)
    if is_admin(user) and payload.locked is not None:
        updates["locked"] = bool(payload.locked)

    if not existing:
        updates.setdefault("uploaded_by", user.sub)
        updates.setdefault("uploaded_by_email", user.email)
        updates.setdefault("uploaded_by_name", user.name)
        updates.setdefault("uploaded_by_role", user.role)
        updates.setdefault("priority", role_priority(user.role))
        updates.setdefault("created_at", now)

    try:
        get_mongo_db().course_materials.update_one(
            {"course_id": course_id, "filename": rel},
            {"$set": updates},
            upsert=True,
        )
    except Exception:
        raise HTTPException(status_code=503, detail="Metadata database unavailable")

    details, _ = _build_source_details(pack)
    match = next((d for d in details if d["name"] == rel), updates)
    return match


@app.delete("/api/courses/{course_id}/sources/{filename:path}")
async def delete_course_source(
    course_id: str,
    filename: str,
    request: Request,
    user: TokenUser = Depends(require_min_role("faculty", course_param="course_id")),
) -> Dict[str, Any]:
    validate_course_id(course_id)
    ensure_course_access(user, course_id)
    pack = get_course(course_id)
    if not pack:
        raise HTTPException(status_code=404, detail=f"Course '{course_id}' not found")
    sources_dir = (Path(pack.path) / "sources").resolve()
    rel = safe_filename_rel(filename)
    target = (sources_dir / rel).resolve()
    if not rel or not str(target).startswith(str(sources_dir)) or not target.is_file():
        raise HTTPException(status_code=404, detail=f"Source file '{rel}' not found")

    existing = _load_material_meta_map(course_id).get(rel) or {}
    ensure_can_override(
        user,
        str(existing.get("uploaded_by_role") or "system"),
        str(existing.get("uploaded_by") or ""),
        locked=bool(existing.get("locked", False)),
        resource_label="course material",
    )

    target.unlink()
    try:
        get_mongo_db().course_materials.delete_one({"course_id": course_id, "filename": rel})
    except Exception:
        pass

    ingest_info = await _trigger_rag_ingest(course_id, request.headers.get("authorization", ""))
    return {"deleted": True, "course_id": course_id, "filename": rel, **ingest_info}


def _validate_course_yaml(course_dir: Path, yaml_content: str) -> CoursePack:
    try:
        return load_course_from_dir(course_dir, yaml_content=yaml_content)
    except ValidationError as exc:
        issue = exc.errors(include_input=False)[0]
        location = ".".join(str(part) for part in issue["loc"])
        raise HTTPException(status_code=400, detail=f"{location}: {issue['msg']}")
    except (TypeError, ValueError, yaml.YAMLError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid course.yaml: {str(exc)[:180]}")


@app.put("/api/courses/{course_id}/yaml")
async def update_course_yaml(
    course_id: str,
    payload: CourseYamlUpdateRequest,
    user: TokenUser = Depends(require_min_role("faculty", course_param="course_id")),
) -> Dict[str, Any]:
    validate_course_id(course_id)
    ensure_course_access(user, course_id)
    pack = get_course(course_id)
    if not pack:
        raise HTTPException(status_code=404, detail=f"Course '{course_id}' not found")

    lock_doc = _get_course_lock_doc(course_id)
    if lock_doc.get("yaml_locked") and not is_admin(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="course.yaml is locked by an administrator",
        )

    try:
        parsed = yaml.safe_load(payload.yaml_content)
    except yaml.YAMLError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid YAML syntax: {str(exc)[:180]}")
    if not isinstance(parsed, dict):
        raise HTTPException(status_code=400, detail="course.yaml must be a YAML mapping")

    # Preserve course id consistency
    if parsed.get("id") and str(parsed["id"]).strip() != course_id:
        raise HTTPException(status_code=400, detail=f"course.yaml 'id' must stay '{course_id}'")

    # Prevent faculty from clearing mandatory safety notices
    if pack.requires_notice and not is_admin(user):
        new_notice = parsed.get("notice")
        if new_notice is None or not str(new_notice).strip():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only administrators can clear or remove a mandatory course notice",
            )

    course_dir = Path(pack.path)
    updated = _validate_course_yaml(course_dir, payload.yaml_content)
    if updated.id != course_id:
        raise HTTPException(status_code=400, detail=f"course.yaml 'id' must stay '{course_id}'")
    with TemporaryDirectory(dir=course_dir) as staging:
        staged_yaml = Path(staging) / "course.yaml"
        staged_yaml.write_text(payload.yaml_content, encoding="utf-8")
        staged_yaml.replace(course_dir / "course.yaml")
    return _enrich_course_dict(updated)


@app.get("/api/courses/{course_id}/yaml")
async def get_course_yaml(
    course_id: str,
    user: TokenUser = Depends(require_min_role("faculty", course_param="course_id")),
) -> Dict[str, Any]:
    validate_course_id(course_id)
    ensure_course_access(user, course_id)
    pack = get_course(course_id)
    if not pack:
        raise HTTPException(status_code=404, detail=f"Course '{course_id}' not found")
    content = (Path(pack.path) / "course.yaml").read_text(encoding="utf-8")
    lock_doc = _get_course_lock_doc(course_id)
    return {
        "course_id": course_id,
        "yaml_content": content,
        "yaml_locked": bool(lock_doc.get("yaml_locked", False)),
        "yaml_locked_by": lock_doc.get("updated_by") or "",
    }


@app.get("/api/courses/{course_id}/roster")
async def get_course_roster(
    course_id: str,
    request: Request,
    user: TokenUser = Depends(require_min_role("faculty", course_param="course_id")),
) -> Dict[str, Any]:
    """Merge enrolled students from Auth with class progress from Practice for Faculty/Admin."""
    validate_course_id(course_id)
    ensure_course_access(user, course_id)
    pack = get_course(course_id)
    if not pack:
        raise HTTPException(status_code=404, detail=f"Course '{course_id}' not found")

    s = get_settings()
    auth_header = request.headers.get("authorization", "")
    headers = {"Authorization": auth_header} if auth_header else {}
    enrolled_students: List[Dict[str, Any]] = []
    assigned_faculty: List[Dict[str, Any]] = []
    stats: Dict[str, Any] = {
        "course_id": course_id,
        "students": 0,
        "lessons_watched": 0,
        "attempts": 0,
        "average_score_pct": 0.0,
        "weakest_topics": [],
        "student_breakdown": [],
    }

    async with httpx.AsyncClient(timeout=15.0) as client:
        roster_task = client.get(f"{s.auth_service_url}/auth/courses/{course_id}/students", headers=headers)
        prog_task = client.get(f"{s.practice_service_url}/practice/faculty/courses/{course_id}/progress", headers=headers)
        r_res, p_res = await asyncio.gather(roster_task, prog_task, return_exceptions=True)

        if isinstance(r_res, httpx.Response) and r_res.status_code == 200:
            data = r_res.json()
            enrolled_students = data.get("students", [])
            assigned_faculty = data.get("faculty", [])
        if isinstance(p_res, httpx.Response) and p_res.status_code == 200:
            stats = p_res.json()

    progress_by_id = {row["user_id"]: row for row in stats.get("student_breakdown", [])}
    merged: List[Dict[str, Any]] = []
    seen_ids = set()

    for st in enrolled_students:
        uid = st["id"]
        seen_ids.add(uid)
        act = progress_by_id.get(uid)
        if act:
            merged.append(
                {
                    **act,
                    "user_name": st.get("name") or act.get("user_name") or uid,
                    "user_email": st.get("email") or act.get("user_email") or "",
                    "enrolled": True,
                    "status": (
                        "On track"
                        if act["average_score_pct"] >= 70
                        else "Needs support"
                    ),
                }
            )
        else:
            merged.append(
                {
                    "user_id": uid,
                    "user_name": st.get("name") or uid,
                    "user_email": st.get("email") or "",
                    "attempts": 0,
                    "lessons_watched": 0,
                    "average_score_pct": 0.0,
                    "weakest_topic": "-",
                    "last_activity_at": None,
                    "enrolled": True,
                    "status": "Not started",
                }
            )

    # Also keep any student with recorded activity even if enrollment changed
    for uid, act in progress_by_id.items():
        if uid not in seen_ids:
            merged.append(
                {
                    **act,
                    "enrolled": False,
                    "status": "On track" if act["average_score_pct"] >= 70 else "Needs support",
                }
            )

    merged.sort(key=lambda r: (0 if r["attempts"] > 0 else 1, r["average_score_pct"], r["user_name"].lower()))

    return {
        **stats,
        "enrolled_count": len(enrolled_students),
        "active_students": stats.get("students", 0),
        "assigned_faculty": assigned_faculty,
        "student_breakdown": merged,
    }


# ---------------------------------------------------------------------------
# Admin routes: kill switch, traces/cost, add course pack, lock YAML (Admin ONLY -> 403 otherwise)
# ---------------------------------------------------------------------------
@app.get("/api/admin/status")
async def admin_status(_admin: TokenUser = Depends(require_roles(["admin"]))) -> Dict[str, Any]:
    return {
        "force_offline": is_kill_switch_on(),
        "cloud_enabled": get_settings().cloud_enabled,
        "cloud": check_cloud_reachable(),
    }


@app.post("/api/admin/kill-switch")
async def admin_kill_switch(
    payload: KillSwitchRequest,
    admin: TokenUser = Depends(require_roles(["admin"])),
) -> Dict[str, Any]:
    res = set_kill_switch(payload.force_offline, updated_by=admin.email)
    return {**res, "cloud": check_cloud_reachable()}


@app.get("/api/admin/traces")
async def admin_traces(
    limit: int = 50,
    _admin: TokenUser = Depends(require_roles(["admin"])),
) -> Dict[str, Any]:
    return get_recent_traces(limit=limit)


@app.post("/api/admin/courses", status_code=status.HTTP_201_CREATED)
async def admin_create_course_pack(
    payload: NewCoursePackRequest,
    _admin: TokenUser = Depends(require_roles(["admin"])),
) -> Dict[str, Any]:
    try:
        cid = validate_course_id(payload.course_id.strip())
        parsed = yaml.safe_load(payload.yaml_content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except yaml.YAMLError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid YAML syntax: {str(exc)[:180]}")
    if not isinstance(parsed, dict):
        raise HTTPException(status_code=400, detail="course.yaml must be a YAML mapping")
    if parsed.get("id") and str(parsed["id"]).strip() != cid:
        raise HTTPException(status_code=400, detail=f"course.yaml 'id' must match '{cid}'")
    if not isinstance(parsed.get("title"), str) or not parsed["title"].strip():
        raise HTTPException(status_code=400, detail="course.yaml needs a title")

    root = Path(get_settings().courses_dir)
    root.mkdir(parents=True, exist_ok=True)
    course_dir = root / cid
    if course_dir.exists() or get_course(cid):
        raise HTTPException(status_code=409, detail=f"Course '{cid}' already exists")

    _validate_course_yaml(course_dir, payload.yaml_content)
    with TemporaryDirectory(dir=root) as staging:
        staged_yaml = Path(staging) / "course.yaml.tmp"
        staged_yaml.write_text(payload.yaml_content, encoding="utf-8")
        try:
            course_dir.mkdir()
        except FileExistsError:
            raise HTTPException(status_code=409, detail=f"Course '{cid}' already exists")

        sources_dir = course_dir / "sources"
        eval_dir = course_dir / "eval"
        try:
            sources_dir.mkdir()
            eval_dir.mkdir()
            staged_yaml.replace(course_dir / "course.yaml")
        except OSError:
            for directory in (eval_dir, sources_dir, course_dir):
                if directory.is_dir():
                    directory.rmdir()
            raise

    return _enrich_course_dict(load_course_from_dir(course_dir))


@app.post("/api/admin/courses/{course_id}/lock")
async def admin_lock_course_yaml(
    course_id: str,
    payload: CourseLockRequest,
    admin: TokenUser = Depends(require_roles(["admin"])),
) -> Dict[str, Any]:
    validate_course_id(course_id)
    pack = get_course(course_id)
    if not pack:
        raise HTTPException(status_code=404, detail=f"Course '{course_id}' not found")
    now = datetime.now(timezone.utc).isoformat()
    doc = {
        "course_id": course_id,
        "yaml_locked": bool(payload.yaml_locked),
        "updated_by": admin.email,
        "updated_at": now,
    }
    try:
        get_mongo_db().course_locks.update_one({"course_id": course_id}, {"$set": doc}, upsert=True)
    except Exception:
        raise HTTPException(status_code=503, detail="Database unavailable")
    return doc


@app.post("/api/admin/courses/{course_id}/eval-file")
async def admin_upload_eval_file(
    course_id: str,
    file: UploadFile = File(...),
    _admin: TokenUser = Depends(require_roles(["admin"])),
) -> Dict[str, Any]:
    validate_course_id(course_id)
    pack = get_course(course_id)
    if not pack:
        raise HTTPException(status_code=404, detail=f"Course '{course_id}' not found")
    max_mb = 5
    raw = await file.read(max_mb * 1024 * 1024 + 1)
    filename = file.filename or "questions.jsonl"
    validate_upload(
        filename=filename,
        content_type=file.content_type or "",
        size_bytes=len(raw),
        allowed_extensions={".jsonl", ".json"},
        allowed_mimes=None,
        max_mb=max_mb,
    )
    try:
        content = raw.decode("utf-8-sig")
        if Path(filename).suffix.lower() == ".json":
            rows = json.loads(content)
            if isinstance(rows, dict):
                rows = [rows]
        else:
            rows = [json.loads(line) for line in content.splitlines() if line.strip()]
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Upload valid UTF-8 JSON or JSON Lines")
    if not isinstance(rows, list) or not rows:
        raise HTTPException(status_code=400, detail="Include at least one evaluation question")
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or any(
            not isinstance(row.get(key), str) or not row[key].strip()
            for key in ("question", "expected_file")
        ):
            raise HTTPException(status_code=400, detail=f"Question {index} needs question and expected_file text")
        page = row.get("expected_page")
        if page is not None and (type(page) is not int or page < 1):
            raise HTTPException(status_code=400, detail=f"Question {index}: expected_page must be a positive integer")

    normalized = "".join(f"{json.dumps(row)}\n" for row in rows)
    eval_path = Path(pack.path) / "eval" / "questions.jsonl"
    eval_path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=eval_path.parent) as staging:
        staged_eval = Path(staging) / eval_path.name
        staged_eval.write_bytes(normalized.encode("utf-8"))
        staged_eval.replace(eval_path)
    return {
        "course_id": course_id,
        "eval_file": "eval/questions.jsonl",
        "size_bytes": len(normalized),
        "num_questions": len(rows),
    }


# ---------------------------------------------------------------------------
# Protected Module Proxies (JWT validated at gateway AND again inside each service!)
# ---------------------------------------------------------------------------
@app.api_route("/api/rag/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def rag_proxy(
    path: str,
    request: Request,
    _user: TokenUser = Depends(get_current_user),
) -> Response:
    return await _proxy_request(request, get_settings().rag_service_url, f"/rag/{path}", timeout_s=180.0)


@app.api_route("/api/teach/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def teach_proxy(
    path: str,
    request: Request,
    _user: TokenUser = Depends(get_current_user),
) -> Response:
    return await _proxy_request(request, get_settings().teach_service_url, f"/teach/{path}", timeout_s=180.0)


@app.api_route("/api/tts/{path:path}", methods=["GET", "POST"])
async def tts_proxy(
    path: str,
    request: Request,
    _user: TokenUser = Depends(get_current_user),
) -> Response:
    return await _proxy_request(request, get_settings().tts_service_url, f"/tts/{path}", timeout_s=90.0)


@app.api_route("/api/practice/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def practice_proxy(
    path: str,
    request: Request,
    _user: TokenUser = Depends(get_current_user),
) -> Response:
    return await _proxy_request(
        request, get_settings().practice_service_url, f"/practice/{path}", timeout_s=180.0
    )


# ---------------------------------------------------------------------------
# Media files (.pptx & generated audio clips on shared /media volume)
# ---------------------------------------------------------------------------
@app.get("/media/{file_path:path}")
async def serve_media(file_path: str):
    media_root = Path(get_settings().media_dir).resolve()
    target = (media_root / safe_filename_rel(file_path)).resolve()
    if not str(target).startswith(str(media_root)) or not target.is_file():
        raise HTTPException(status_code=404, detail="Media file not found")
    mime, _ = mimetypes.guess_type(str(target))
    return FileResponse(path=str(target), media_type=mime or "application/octet-stream")


# ---------------------------------------------------------------------------
# Catch-all reverse proxy to React + Vite SPA container (single public URL!)
# ---------------------------------------------------------------------------
@app.api_route("/{full_path:path}", methods=["GET", "HEAD"])
async def web_proxy(full_path: str, request: Request) -> Response:
    if full_path.startswith("api/"):
        return JSONResponse(status_code=404, content={"detail": "API route not found"})
    return await _proxy_request(request, get_settings().web_service_url, f"/{full_path}", timeout_s=30.0)
