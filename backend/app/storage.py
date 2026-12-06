"""Stores redacted job logs on disk (a Docker volume in compose). Only redacted text is ever written."""

import re
from pathlib import Path

from app.config import get_settings

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def _root() -> Path:
    return Path(get_settings().data_dir).resolve() / "logs"


def log_key(repo_full_name: str, run_id: int, attempt: int, job_id: int) -> str:
    return f"{_SAFE.sub('_', repo_full_name)}/{run_id}-{attempt}/{job_id}.log"


def save_log(key: str, text: str) -> str:
    path = _root() / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return key


def read_log(key: str) -> str | None:
    root = _root()
    path = (root / key).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return None
    return path.read_text(encoding="utf-8")
