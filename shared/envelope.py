from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class SourceRef(BaseModel):
    file: str
    page: int = 1


class ModelInfo(BaseModel):
    provider: str
    name: str
    mode: Literal["online", "offline"]


class MetricsInfo(BaseModel):
    latency_ms: int = 0
    tokens_in: int = 0
    tokens_out: int = 0


class CommonEnvelope(BaseModel):
    """Mandatory response envelope shared by every module in KLH-AI Tutor."""

    course_id: str
    task: str
    modality: str
    result: Dict[str, Any] = Field(default_factory=dict)
    sources: List[SourceRef] = Field(default_factory=list)
    notice: Optional[str] = None
    model: ModelInfo
    metrics: MetricsInfo = Field(default_factory=MetricsInfo)
    error: Optional[str] = None


def build_envelope(
    *,
    course_id: str,
    task: str,
    modality: str,
    result: Dict[str, Any],
    sources: Optional[List[SourceRef]] = None,
    notice: Optional[str] = None,
    provider: str = "system",
    model_name: str = "internal",
    mode: Literal["online", "offline"] = "online",
    latency_ms: int = 0,
    tokens_in: int = 0,
    tokens_out: int = 0,
    error: Optional[str] = None,
) -> Dict[str, Any]:
    env = CommonEnvelope(
        course_id=course_id,
        task=task,
        modality=modality,
        result=result,
        sources=sources or [],
        notice=notice,
        model=ModelInfo(provider=provider, name=model_name, mode=mode),
        metrics=MetricsInfo(latency_ms=latency_ms, tokens_in=tokens_in, tokens_out=tokens_out),
        error=error,
    )
    return env.model_dump()
