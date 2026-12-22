from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, Tuple

from shared.config import get_settings

_VER_RE = re.compile(r"^(?P<task>.+)\.v(?P<ver>\d+)\.txt$")


def load_prompt(task: str, version: str | None = None) -> Tuple[str, str]:
    """Load a versioned prompt file from prompts/<task>.vN.txt.

    Returns (template_text, prompt_filename).
    """
    prompts_dir = Path(get_settings().prompts_dir)
    if version:
        candidate = prompts_dir / f"{task}.{version}.txt"
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8"), candidate.name

    best_ver = -1
    best_path: Path | None = None
    if prompts_dir.is_dir():
        for entry in prompts_dir.iterdir():
            m = _VER_RE.match(entry.name)
            if m and m.group("task") == task:
                ver_num = int(m.group("ver"))
                if ver_num > best_ver:
                    best_ver = ver_num
                    best_path = entry

    if best_path is None:
        raise FileNotFoundError(f"No versioned prompt found for task '{task}' in {prompts_dir}")
    return best_path.read_text(encoding="utf-8"), best_path.name


def render_prompt(template: str, variables: Dict[str, str]) -> str:
    """Safely substitute {{key}} placeholders without interfering with JSON braces."""
    rendered = template
    for key, value in variables.items():
        rendered = rendered.replace("{{" + key + "}}", str(value))
    return rendered
