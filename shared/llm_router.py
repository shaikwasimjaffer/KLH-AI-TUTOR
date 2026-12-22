from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Literal, Optional, Type, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from shared.config import get_settings
from shared.guardrails import redact_secrets
from shared.tracer import is_kill_switch_on, record_trace

T = TypeVar("T", bound=BaseModel)


@dataclass
class LLMCallResult:
    data: Any  # dict or validated Pydantic model
    provider: str
    model: str
    mode: Literal["online", "offline"]
    latency_ms: int
    tokens_in: int
    tokens_out: int
    raw_text: str = ""
    fallback_reason: Optional[str] = None


def extract_json_object(text: str) -> Dict[str, Any]:
    """Robustly extract a JSON object from an LLM response (handles code fences)."""
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.IGNORECASE)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
        raise ValueError("Expected top-level JSON object")
    except Exception:
        pass
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        parsed = json.loads(raw[start : end + 1])
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("No valid JSON object found in model output")


def _approx_tokens(text: str) -> int:
    return max(1, len((text or "").split()) * 4 // 3)


def _call_gemini(
    prompt: str,
    *,
    system_prompt: str = "",
    image_bytes: Optional[bytes] = None,
    image_mime: str = "image/png",
    json_mode: bool = True,
) -> tuple[str, int, int, str]:
    settings = get_settings()
    if not settings.gemini_api_key:
        raise RuntimeError("Missing GEMINI_API_KEY")
    model = settings.gemini_model
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    parts: List[Dict[str, Any]] = [{"text": prompt}]
    if image_bytes:
        parts.append(
            {
                "inline_data": {
                    "mime_type": image_mime,
                    "data": base64.b64encode(image_bytes).decode("ascii"),
                }
            }
        )
    body: Dict[str, Any] = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"temperature": 0.2},
    }
    if json_mode:
        body["generationConfig"]["responseMimeType"] = "application/json"
    if system_prompt:
        body["systemInstruction"] = {"parts": [{"text": system_prompt}]}

    with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
        resp = client.post(url, params={"key": settings.gemini_api_key}, json=body)
        if resp.status_code == 429:
            raise RuntimeError("Gemini rate limit (429)")
        resp.raise_for_status()
        payload = resp.json()

    candidates = payload.get("candidates") or []
    if not candidates:
        raise RuntimeError("Gemini returned no candidates")
    text_parts = candidates[0].get("content", {}).get("parts") or []
    text = "".join(p.get("text", "") for p in text_parts)
    usage = payload.get("usageMetadata") or {}
    t_in = int(usage.get("promptTokenCount") or _approx_tokens(prompt))
    t_out = int(usage.get("candidatesTokenCount") or _approx_tokens(text))
    return text, t_in, t_out, model


def _call_groq(
    prompt: str,
    *,
    system_prompt: str = "",
    json_mode: bool = True,
) -> tuple[str, int, int, str]:
    settings = get_settings()
    if not settings.groq_api_key:
        raise RuntimeError("Missing GROQ_API_KEY")
    model = settings.groq_model
    messages: List[Dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})
    body: Dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": 0.2,
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    headers = {"Authorization": f"Bearer {settings.groq_api_key}"}

    with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
        resp = client.post("https://api.groq.com/openai/v1/chat/completions", headers=headers, json=body)
        if resp.status_code == 429:
            raise RuntimeError("Groq rate limit (429)")
        resp.raise_for_status()
        payload = resp.json()

    text = payload["choices"][0]["message"]["content"]
    usage = payload.get("usage") or {}
    t_in = int(usage.get("prompt_tokens") or _approx_tokens(prompt))
    t_out = int(usage.get("completion_tokens") or _approx_tokens(text))
    return text, t_in, t_out, model


def _call_ollama(
    prompt: str,
    *,
    system_prompt: str = "",
    image_bytes: Optional[bytes] = None,
    json_mode: bool = True,
) -> tuple[str, int, int, str]:
    settings = get_settings()
    model = settings.ollama_vision_model if image_bytes else settings.ollama_model
    full_prompt = f"{system_prompt}\n\n{prompt}".strip() if system_prompt else prompt
    body: Dict[str, Any] = {
        "model": model,
        "prompt": full_prompt,
        "stream": False,
        "options": {"temperature": 0.2},
    }
    if json_mode:
        body["format"] = "json"
    if image_bytes:
        body["images"] = [base64.b64encode(image_bytes).decode("ascii")]

    # Ollama on CPU can take longer than cloud APIs
    with httpx.Client(timeout=max(settings.llm_timeout_seconds, 90.0)) as client:
        resp = client.post(f"{settings.ollama_url.rstrip('/')}/api/generate", json=body)
        resp.raise_for_status()
        payload = resp.json()

    text = payload.get("response", "")
    t_in = int(payload.get("prompt_eval_count") or _approx_tokens(full_prompt))
    t_out = int(payload.get("eval_count") or _approx_tokens(text))
    return text, t_in, t_out, model


def check_cloud_reachable() -> Dict[str, Any]:
    """Report whether cloud API keys exist and kill switch is off (used by gateway /health)."""
    settings = get_settings()
    kill_on = is_kill_switch_on()
    has_gemini = bool(settings.gemini_api_key)
    has_groq = bool(settings.groq_api_key)
    reachable = (not kill_on) and (has_gemini or has_groq)
    return {
        "cloud_reachable": reachable,
        "force_offline": kill_on,
        "gemini_configured": has_gemini,
        "groq_configured": has_groq,
    }


def generate_structured(
    *,
    course_id: str,
    task: str,
    prompt: str,
    schema: Type[T],
    system_prompt: str = "",
    image_bytes: Optional[bytes] = None,
    image_mime: str = "image/png",
    user_id: Optional[str] = None,
) -> LLMCallResult:
    """Route LLM call with Pydantic validation, 1 retry on validation error, then Ollama fallback.

    PDF contract (p. 6):
    - On invalid output, retry once with the validation error in the prompt.
    - Then fall back to the offline model.
    - On timeout, rate limit, missing key, or kill switch, go straight to offline.
    """
    settings = get_settings()
    start = time.monotonic()
    fallback_reason: Optional[str] = None
    kill_on = is_kill_switch_on()

    providers: List[str] = []
    if not kill_on:
        if settings.gemini_api_key:
            providers.append("gemini")
        if settings.groq_api_key and not image_bytes:
            providers.append("groq")
    else:
        fallback_reason = "kill_switch_or_cloud_disabled"

    # Attempt online providers first
    for prov in providers:
        attempt_prompt = prompt
        for attempt in range(2):  # Initial try + 1 retry on ValidationError
            try:
                if prov == "gemini":
                    raw, t_in, t_out, mname = _call_gemini(
                        attempt_prompt,
                        system_prompt=system_prompt,
                        image_bytes=image_bytes,
                        image_mime=image_mime,
                        json_mode=True,
                    )
                else:
                    raw, t_in, t_out, mname = _call_groq(
                        attempt_prompt,
                        system_prompt=system_prompt,
                        json_mode=True,
                    )
                parsed_dict = extract_json_object(raw)
                validated = schema.model_validate(parsed_dict)
                latency_ms = int((time.monotonic() - start) * 1000)
                record_trace(
                    course_id=course_id,
                    task=task,
                    model=mname,
                    provider=prov,
                    mode="online",
                    latency_ms=latency_ms,
                    tokens_in=t_in,
                    tokens_out=t_out,
                    user_id=user_id,
                )
                return LLMCallResult(
                    data=validated,
                    provider=prov,
                    model=mname,
                    mode="online",
                    latency_ms=latency_ms,
                    tokens_in=t_in,
                    tokens_out=t_out,
                    raw_text=raw,
                )
            except (ValidationError, ValueError) as exc:
                err_msg = redact_secrets(str(exc))[:600]
                fallback_reason = f"{prov}_validation_error: {err_msg}"
                if attempt == 0:
                    attempt_prompt = (
                        f"{prompt}\n\n"
                        f"Your previous output failed validation with this error:\n{err_msg}\n"
                        "Fix it and return ONLY a single valid JSON object matching the schema."
                    )
                    continue
                break
            except Exception as exc:
                fallback_reason = f"{prov}_error: {redact_secrets(str(exc))[:300]}"
                break

    if not providers and not fallback_reason:
        fallback_reason = "no_cloud_api_key_configured"

    # Automatic fallback to local Ollama
    offline_prompt = prompt
    last_err: Optional[str] = None
    for attempt in range(2):
        try:
            raw, t_in, t_out, mname = _call_ollama(
                offline_prompt,
                system_prompt=system_prompt,
                image_bytes=image_bytes,
                json_mode=True,
            )
            parsed_dict = extract_json_object(raw)
            validated = schema.model_validate(parsed_dict)
            latency_ms = int((time.monotonic() - start) * 1000)
            record_trace(
                course_id=course_id,
                task=task,
                model=mname,
                provider="ollama",
                mode="offline",
                latency_ms=latency_ms,
                tokens_in=t_in,
                tokens_out=t_out,
                user_id=user_id,
            )
            return LLMCallResult(
                data=validated,
                provider="ollama",
                model=mname,
                mode="offline",
                latency_ms=latency_ms,
                tokens_in=t_in,
                tokens_out=t_out,
                raw_text=raw,
                fallback_reason=fallback_reason,
            )
        except (ValidationError, ValueError) as exc:
            last_err = redact_secrets(str(exc))[:400]
            if attempt == 0:
                offline_prompt = (
                    f"{prompt}\n\nPrevious JSON failed validation: {last_err}\n"
                    "Return ONLY valid JSON."
                )
        except Exception as exc:
            last_err = redact_secrets(str(exc))[:300]
            break

    latency_ms = int((time.monotonic() - start) * 1000)
    record_trace(
        course_id=course_id,
        task=task,
        model=settings.ollama_model,
        provider="ollama",
        mode="offline",
        latency_ms=latency_ms,
        user_id=user_id,
        error=last_err or fallback_reason,
    )
    raise RuntimeError(
        f"Both online and offline LLMs failed. Online reason: {fallback_reason}. "
        f"Offline error: {last_err}"
    )
