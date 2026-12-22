from __future__ import annotations

import asyncio
import math
import os
import shutil
import struct
import subprocess
import time
import uuid
import wave
from pathlib import Path
from typing import Any, Dict, Literal, Optional

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from shared.auth_deps import TokenUser, get_current_user
from shared.config import get_settings
from shared.guardrails import safe_filename
from shared.tracer import is_kill_switch_on, record_trace

app = FastAPI(title="KLH-AI Tutor TTS Worker", version="1.0.0")


class SynthesizeRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2500)
    course_id: str = "general"
    lesson_id: str = "ad_hoc"
    clip_name: str = "clip"
    voice: Optional[str] = None
    force_mode: Optional[Literal["online", "offline"]] = None


def _get_wav_duration(path: Path) -> float:
    try:
        with wave.open(str(path), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            return round(frames / float(rate), 2) if rate else 0.0
    except Exception:
        return 0.0


def _get_media_duration(path: Path) -> float:
    if path.suffix.lower() == ".wav":
        return _get_wav_duration(path)
    try:
        from mutagen.mp3 import MP3

        return round(float(MP3(str(path)).info.length), 2)
    except Exception:
        pass
    # Fallback rough estimate at ~140 words/min
    return 0.0


def _estimate_duration_from_text(text: str) -> float:
    words = max(1, len((text or "").split()))
    return round(words / (140.0 / 60.0), 2)


def _synthesize_piper(text: str, out_wav: Path) -> float:
    """Offline synthesis via Piper CLI binary."""
    settings = get_settings()
    piper_bin = shutil.which("piper")
    model_path = Path(settings.piper_model_path)
    if not piper_bin or not model_path.is_file():
        raise RuntimeError("Piper binary or ONNX model not available")

    tmp_wav = out_wav.with_suffix(".tmp.wav")
    proc = subprocess.run(
        [piper_bin, "--model", str(model_path), "--output_file", str(tmp_wav)],
        input=text.encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=45,
        check=False,
    )
    if proc.returncode != 0 or not tmp_wav.is_file():
        err = proc.stderr.decode("utf-8", errors="ignore")[:200]
        raise RuntimeError(f"Piper failed: {err}")
    os.replace(tmp_wav, out_wav)
    return _get_wav_duration(out_wav) or _estimate_duration_from_text(text)


def _synthesize_espeak_or_tone(text: str, out_wav: Path) -> float:
    """Secondary local offline fallback (espeak-ng -> valid WAV beep cadence)."""
    tmp_wav = out_wav.with_suffix(".tmp.wav")
    espeak = shutil.which("espeak-ng") or shutil.which("espeak")
    if espeak:
        proc = subprocess.run(
            [espeak, "-v", "en-in", "-s", "145", "-w", str(tmp_wav), text],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
            check=False,
        )
        if proc.returncode == 0 and tmp_wav.is_file():
            os.replace(tmp_wav, out_wav)
            return _get_wav_duration(out_wav) or _estimate_duration_from_text(text)

    # Last-resort valid silent WAV so offline player never crashes during testing
    duration_s = max(1.5, min(15.0, _estimate_duration_from_text(text)))
    sample_rate = 16000
    n_samples = int(sample_rate * duration_s)
    with wave.open(str(tmp_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<" + "h" * n_samples, *([0] * n_samples)))
    os.replace(tmp_wav, out_wav)
    return round(duration_s, 2)


async def _synthesize_edge_tts(text: str, voice: str, out_mp3: Path) -> float:
    """Free online Indian English neural voice via edge-tts (no API key required)."""
    import edge_tts

    tmp_mp3 = out_mp3.with_suffix(".tmp.mp3")
    communicate = edge_tts.Communicate(text=text, voice=voice, rate="+0%")
    await asyncio.wait_for(communicate.save(str(tmp_mp3)), timeout=30.0)
    if not tmp_mp3.is_file() or tmp_mp3.stat().st_size == 0:
        raise RuntimeError("edge-tts produced an empty file")
    os.replace(tmp_mp3, out_mp3)
    return _get_media_duration(out_mp3) or _estimate_duration_from_text(text)


@app.get("/health")
def health() -> Dict[str, Any]:
    s = get_settings()
    piper_ready = bool(shutil.which("piper")) and Path(s.piper_model_path).is_file()
    espeak_ready = bool(shutil.which("espeak-ng") or shutil.which("espeak"))
    return {
        "service": "tts",
        "worker_host": os.uname().nodename if hasattr(os, "uname") else os.getenv("HOSTNAME", "local"),
        "status": "ok",
        "online_provider": s.tts_online_provider,
        "online_voice": s.tts_online_voice,
        "piper_ready": piper_ready,
        "espeak_ready": espeak_ready,
    }


@app.post("/tts/synthesize")
async def synthesize(
    payload: SynthesizeRequest,
    _user: TokenUser = Depends(get_current_user),
) -> Dict[str, Any]:
    """Stateless synthesis endpoint — safe for docker compose up -d --scale tts=2."""
    start = time.monotonic()
    settings = get_settings()
    lesson_dir_name = safe_filename(payload.lesson_id)
    clip_base = safe_filename(payload.clip_name)
    if clip_base.endswith((".mp3", ".wav")):
        clip_base = Path(clip_base).stem

    media_root = Path(settings.media_dir)
    out_dir = media_root / lesson_dir_name
    out_dir.mkdir(parents=True, exist_ok=True)

    # Pick unique filename suffix only if overwriting could collide; atomic rename keeps readers safe
    kill_on = is_kill_switch_on()
    use_offline = kill_on or payload.force_mode == "offline"
    voice = payload.voice or settings.tts_online_voice
    # Friendly mapping if course.yaml passes descriptive string like "en-IN, calm, 140 words per minute"
    if "," in voice or " " in voice:
        voice = settings.tts_online_voice

    if not use_offline:
        out_mp3 = out_dir / f"{clip_base}.mp3"
        try:
            duration_s = await _synthesize_edge_tts(payload.text, voice, out_mp3)
            latency_ms = int((time.monotonic() - start) * 1000)
            record_trace(
                course_id=payload.course_id,
                task="tts_synthesize",
                provider=settings.tts_online_provider,
                model=voice,
                mode="online",
                latency_ms=latency_ms,
                audio_s=duration_s,
            )
            return {
                "url": f"/media/{lesson_dir_name}/{out_mp3.name}",
                "duration_s": duration_s,
                "provider": settings.tts_online_provider,
                "voice": voice,
                "mode": "online",
                "worker_id": os.getenv("HOSTNAME", uuid.uuid4().hex[:6]),
                "latency_ms": latency_ms,
            }
        except Exception:
            # Automatic fallback to offline TTS
            pass

    out_wav = out_dir / f"{clip_base}.wav"
    provider_used = "piper"
    model_used = Path(settings.piper_model_path).name
    try:
        duration_s = _synthesize_piper(payload.text, out_wav)
    except Exception:
        provider_used = "espeak-ng" if (shutil.which("espeak-ng") or shutil.which("espeak")) else "offline-wav"
        model_used = provider_used
        duration_s = _synthesize_espeak_or_tone(payload.text, out_wav)

    latency_ms = int((time.monotonic() - start) * 1000)
    record_trace(
        course_id=payload.course_id,
        task="tts_synthesize",
        provider=provider_used,
        model=model_used,
        mode="offline",
        latency_ms=latency_ms,
        audio_s=duration_s,
    )
    return {
        "url": f"/media/{lesson_dir_name}/{out_wav.name}",
        "duration_s": duration_s,
        "provider": provider_used,
        "voice": model_used,
        "mode": "offline",
        "worker_id": os.getenv("HOSTNAME", uuid.uuid4().hex[:6]),
        "latency_ms": latency_ms,
    }
