from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml
from pydantic import BaseModel, Field

from shared.config import get_settings

# PDF rule (p. 3): Clusters A and B, and SDP #12, #26, #27 and #28 must show
# their course notice on every answer (and title slide) and say when to see a professional.
MANDATORY_NOTICE_SDP_NOS = {2, 5, 12, 19, 20, 24, 1, 9, 18, 26, 27, 28, 30}
MANDATORY_NOTICE_CLUSTERS = ("health", "life sciences", "law", "finance", "public services")


class TaskSpec(BaseModel):
    name: str
    extra_fields: List[str] = Field(default_factory=list)


class TasksConfig(BaseModel):
    text: TaskSpec = Field(default_factory=lambda: TaskSpec(name="answer_question"))
    image: TaskSpec = Field(default_factory=lambda: TaskSpec(name="check_image"))
    audio: TaskSpec = Field(default_factory=lambda: TaskSpec(name="score_spoken_answer"))


class TeachConfig(BaseModel):
    slides: str = "6-8"
    voice: str = "en-IN, calm, 140 words per minute"
    layouts: List[str] = Field(
        default_factory=lambda: [
            "title",
            "objectives",
            "bullets",
            "compare",
            "diagram",
            "worked_example",
            "summary",
        ]
    )


class CoursePack(BaseModel):
    id: str
    title: str
    sdp_no: int = 0
    cluster: str = "General"
    audience: str = "University students"
    persona: str = "Clear, encouraging tutor grounded strictly in course materials."
    notice: Optional[str] = None
    topics: List[str] = Field(default_factory=list)
    tasks: TasksConfig = Field(default_factory=TasksConfig)
    teach: TeachConfig = Field(default_factory=TeachConfig)
    refuse_when: str = "no source supports the answer"
    path: str = ""
    source_files: List[str] = Field(default_factory=list)
    has_eval: bool = False
    requires_notice: bool = False

    def effective_notice(self) -> Optional[str]:
        if self.notice and self.notice.strip():
            return self.notice.strip()
        if self.requires_notice:
            return (
                "Education only. Consult a qualified professional before making real-world "
                "medical, legal, or financial decisions."
            )
        return None


_SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{1,80}$")


def validate_course_id(course_id: str) -> str:
    if not _SAFE_ID_RE.match(course_id):
        raise ValueError(f"Invalid course_id '{course_id}'")
    return course_id


def _check_requires_notice(data: Dict[str, Any]) -> bool:
    sdp_no = int(data.get("sdp_no", 0) or 0)
    if sdp_no in MANDATORY_NOTICE_SDP_NOS:
        return True
    cluster = str(data.get("cluster", "")).lower()
    if cluster in ("a", "b") or cluster.startswith("a.") or cluster.startswith("b."):
        return True
    return any(kw in cluster for kw in MANDATORY_NOTICE_CLUSTERS)


def load_course_from_dir(course_dir: Path, *, yaml_content: Optional[str] = None) -> CoursePack:
    yaml_path = course_dir / "course.yaml"
    if yaml_content is None:
        if not yaml_path.is_file():
            raise FileNotFoundError(f"Missing course.yaml in {course_dir}")
        yaml_content = yaml_path.read_text(encoding="utf-8")
    raw = yaml.safe_load(yaml_content) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid YAML root in {yaml_path}")

    course_id = str(raw.get("id") or course_dir.name).strip()
    validate_course_id(course_id)
    raw["id"] = course_id
    raw.setdefault("title", course_id.replace("-", " ").title())

    # Normalize tasks if provided partially
    if isinstance(raw.get("tasks"), dict):
        tasks = dict(raw["tasks"])
        for key, default_name in (
            ("text", "answer_question"),
            ("image", "check_image"),
            ("audio", "score_spoken_answer"),
        ):
            val = tasks.get(key)
            if isinstance(val, str):
                tasks[key] = {"name": val, "extra_fields": []}
            elif val is None:
                tasks[key] = {"name": default_name, "extra_fields": []}
        raw["tasks"] = tasks

    sources_dir = course_dir / "sources"
    source_files: List[str] = []
    if sources_dir.is_dir():
        for entry in sorted(sources_dir.rglob("*")):
            if entry.is_file() and not entry.name.startswith("."):
                source_files.append(str(entry.relative_to(sources_dir)).replace("\\", "/"))

    eval_file = course_dir / "eval" / "questions.jsonl"
    raw["path"] = str(course_dir)
    raw["source_files"] = source_files
    raw["has_eval"] = eval_file.is_file()
    raw["requires_notice"] = _check_requires_notice(raw)

    pack = CoursePack.model_validate(raw)
    if pack.requires_notice and not pack.notice:
        pack.notice = pack.effective_notice()
    return pack


def list_courses(courses_dir: Optional[str] = None) -> List[CoursePack]:
    root = Path(courses_dir or get_settings().courses_dir)
    if not root.is_dir():
        return []
    packs: List[CoursePack] = []
    for child in sorted(root.iterdir()):
        if child.is_dir() and (child / "course.yaml").is_file():
            try:
                packs.append(load_course_from_dir(child))
            except Exception:
                # Skip malformed folders without crashing the entire platform
                continue
    return packs


def get_course(course_id: str, courses_dir: Optional[str] = None) -> Optional[CoursePack]:
    validate_course_id(course_id)
    root = Path(courses_dir or get_settings().courses_dir)
    direct = root / course_id
    if direct.is_dir() and (direct / "course.yaml").is_file():
        return load_course_from_dir(direct)
    for pack in list_courses(str(root)):
        if pack.id == course_id:
            return pack
    return None
