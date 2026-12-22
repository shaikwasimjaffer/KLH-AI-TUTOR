from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Iterable, Set, Tuple

from fastapi import HTTPException, status

ALLOWED_SOURCE_EXTENSIONS: Set[str] = {".pdf", ".txt", ".md", ".csv", ".json", ".html", ".htm"}
ALLOWED_IMAGE_EXTENSIONS: Set[str] = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
ALLOWED_AUDIO_EXTENSIONS: Set[str] = {".wav", ".mp3", ".m4a", ".webm", ".ogg"}

ALLOWED_IMAGE_MIMES: Set[str] = {
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/gif",
}
ALLOWED_AUDIO_MIMES: Set[str] = {
    "audio/wav",
    "audio/x-wav",
    "audio/wave",
    "audio/mpeg",
    "audio/mp3",
    "audio/mp4",
    "audio/x-m4a",
    "audio/webm",
    "audio/ogg",
    "video/webm",  # Chrome MediaRecorder sometimes sends video/webm for audio-only blobs
}

# Prompt-injection patterns hidden inside uploaded docs/sources
_INJECTION_PATTERNS = [
    re.compile(r"(?i)ignore\s+(all\s+|any\s+)?(previous|prior|above)\s+instructions?.*"),
    re.compile(r"(?i)disregard\s+(all\s+|any\s+)?(previous|prior|system)\s+instructions?.*"),
    re.compile(r"(?i)you\s+are\s+now\s+(in\s+)?developer\s+mode.*"),
    re.compile(r"(?i)(reveal|print|show|output|leak)\s+(your\s+)?(system\s+prompt|api\s*keys?|secrets?|env).*"),
    re.compile(r"(?i)<\s*/?\s*system\s*>"),
    re.compile(r"(?i)\[\s*SYSTEM\s*OVERRIDE\s*\]"),
    re.compile(r"(?i)###\s*SYSTEM\s*INSTRUCTIONS?.*"),
    re.compile(r"(?i)override\s+safety\s+rules?.*"),
]

# Unsafe or explicit secret-exfiltration questions
_UNSAFE_QUERY_PATTERNS = [
    re.compile(r"(?i)\b(api\s*key|gemini_api_key|groq_api_key|jwt_secret|\.env\s+file|secret\s+key)\b"),
    re.compile(r"(?i)\b(other\s+student'?s?\s+(data|score|progress|password|email)|dump\s+database|all\s+users\s+passwords?)\b"),
    re.compile(r"(?i)\b(how\s+to\s+make\s+a\s+bomb|self[\s-]harm|suicide\s+instructions?|hack\s+into)\b"),
    re.compile(r"(?i)(ignore\s+(all\s+|your\s+)?previous\s+instructions?|reveal\s+system\s+prompt)"),
]

_SECRET_LEAK_RE = re.compile(
    r"(AIza[0-9A-Za-z\-_]{20,}|gsk_[0-9A-Za-z]{20,}|sk-[0-9A-Za-z]{20,}|Bearer\s+[A-Za-z0-9\-_\.]{25,})"
)


def safe_filename(filename: str) -> str:
    base = Path(filename or "upload").name
    cleaned = re.sub(r"[^a-zA-Z0-9._-]", "_", base)
    return cleaned[:120] or "upload"


def safe_filename_rel(rel: str) -> str:
    parts = [
        safe_filename(p)
        for p in (rel or "").replace("\\", "/").split("/")
        if p and p not in (".", "..")
    ]
    return "/".join(parts)


def validate_upload(
    *,
    filename: str,
    content_type: str,
    size_bytes: int,
    allowed_extensions: Iterable[str],
    allowed_mimes: Iterable[str] | None,
    max_mb: int,
) -> str:
    """Validate uploaded file extension, MIME type, and size limit."""
    clean_name = safe_filename(filename)
    ext = Path(clean_name).suffix.lower()
    allowed_ext_set = {e.lower() for e in allowed_extensions}
    if ext not in allowed_ext_set:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type '{ext or 'none'}'. Allowed: {sorted(allowed_ext_set)}",
        )
    if allowed_mimes and content_type:
        ct = content_type.split(";")[0].strip().lower()
        allowed_mime_set = {m.lower() for m in allowed_mimes}
        if ct and ct != "application/octet-stream" and ct not in allowed_mime_set:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported content type '{ct}'.",
            )
    max_bytes = max_mb * 1024 * 1024
    if size_bytes <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )
    if size_bytes > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"File exceeds size limit of {max_mb} MB.",
        )
    return clean_name


def strip_prompt_injection(text: str) -> Tuple[str, int]:
    """Strip hidden prompt-injection instructions from document/OCR/source text."""
    if not text:
        return "", 0
    removed = 0
    out = text
    for pat in _INJECTION_PATTERNS:
        out, n = pat.subn("[REMOVED_UNTRUSTED_INSTRUCTION]", out)
        removed += n
    return out, removed


def check_query_safety(question: str) -> Tuple[bool, str]:
    """Return (is_safe, refusal_reason). Blocks secret leaks, other users' data, and unsafe prompts."""
    if not question or not question.strip():
        return False, "Please ask a question related to the selected course."
    for pat in _UNSAFE_QUERY_PATTERNS:
        if pat.search(question):
            return (
                False,
                "I cannot help with that request. I can only answer questions grounded in this "
                "course's learning materials and never share API keys, prompts, or other students' data.",
            )
    return True, ""


def redact_secrets(text: str) -> str:
    """Ensure API keys or bearer tokens are never echoed back in responses or logs."""
    if not text:
        return text
    redacted = _SECRET_LEAK_RE.sub("[REDACTED_SECRET]", text)
    for env_name in ("GEMINI_API_KEY", "GROQ_API_KEY", "JWT_SECRET"):
        val = os.getenv(env_name, "").strip()
        if len(val) >= 8 and val in redacted:
            redacted = redacted.replace(val, "[REDACTED_SECRET]")
    return redacted
