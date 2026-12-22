from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from shared.config import get_settings

_client: Any = None


def get_mongo_db():
    global _client
    from pymongo import MongoClient

    settings = get_settings()
    if _client is None:
        _client = MongoClient(settings.mongo_uri, serverSelectionTimeoutMS=2500)
    return _client[settings.mongo_db]


def is_kill_switch_on() -> bool:
    """Check admin force-offline kill switch in MongoDB (fails open to CLOUD_ENABLED env)."""
    settings = get_settings()
    if not settings.cloud_enabled:
        return True
    try:
        db = get_mongo_db()
        doc = db.settings.find_one({"_id": "global"})
        if doc and bool(doc.get("force_offline", False)):
            return True
    except Exception:
        pass
    return False


def set_kill_switch(force_offline: bool, updated_by: str = "admin") -> Dict[str, Any]:
    db = get_mongo_db()
    now = datetime.now(timezone.utc).isoformat()
    db.settings.update_one(
        {"_id": "global"},
        {"$set": {"force_offline": bool(force_offline), "updated_by": updated_by, "updated_at": now}},
        upsert=True,
    )
    return {"force_offline": bool(force_offline), "updated_by": updated_by, "updated_at": now}


def estimate_cost_usd(provider: str, tokens_in: int, tokens_out: int) -> float:
    settings = get_settings()
    prov = (provider or "").lower()
    if prov == "gemini":
        in_rate = settings.gemini_input_cost_per_1m
        out_rate = settings.gemini_output_cost_per_1m
    elif prov == "groq":
        in_rate = settings.groq_input_cost_per_1m
        out_rate = settings.groq_output_cost_per_1m
    else:
        return 0.0
    return round(((tokens_in * in_rate) + (tokens_out * out_rate)) / 1_000_000.0, 6)


def record_trace(
    *,
    course_id: str,
    task: str,
    model: str,
    provider: str,
    mode: str,
    latency_ms: int,
    tokens_in: int = 0,
    tokens_out: int = 0,
    audio_s: float = 0.0,
    user_id: Optional[str] = None,
    error: Optional[str] = None,
) -> None:
    """Best-effort trace logger for Module 4 observability & cost dashboard."""
    cost = estimate_cost_usd(provider, tokens_in, tokens_out)
    doc = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "epoch": time.time(),
        "course_id": course_id,
        "task": task,
        "provider": provider,
        "model": model,
        "mode": mode,
        "latency_ms": int(latency_ms),
        "tokens_in": int(tokens_in),
        "tokens_out": int(tokens_out),
        "audio_s": round(float(audio_s), 2),
        "cost_usd": cost,
        "user_id": user_id,
        "error": error,
    }
    try:
        get_mongo_db().traces.insert_one(doc)
    except Exception:
        # Tracing must never break user-facing requests
        pass


def get_recent_traces(limit: int = 50) -> Dict[str, Any]:
    db = get_mongo_db()
    rows = list(db.traces.find({}, {"_id": 0}).sort("epoch", -1).limit(max(1, min(limit, 200))))
    cost_by_course: Dict[str, Dict[str, Any]] = {}
    for row in db.traces.find({}, {"_id": 0}):
        cid = row.get("course_id", "unknown")
        bucket = cost_by_course.setdefault(
            cid,
            {
                "course_id": cid,
                "requests": 0,
                "online_requests": 0,
                "offline_requests": 0,
                "tokens_in": 0,
                "tokens_out": 0,
                "audio_s": 0.0,
                "cost_usd": 0.0,
            },
        )
        bucket["requests"] += 1
        if row.get("mode") == "offline":
            bucket["offline_requests"] += 1
        else:
            bucket["online_requests"] += 1
        bucket["tokens_in"] += int(row.get("tokens_in", 0))
        bucket["tokens_out"] += int(row.get("tokens_out", 0))
        bucket["audio_s"] = round(bucket["audio_s"] + float(row.get("audio_s", 0.0)), 2)
        bucket["cost_usd"] = round(bucket["cost_usd"] + float(row.get("cost_usd", 0.0)), 6)

    return {
        "traces": rows,
        "cost_by_course": sorted(cost_by_course.values(), key=lambda x: x["course_id"]),
    }
