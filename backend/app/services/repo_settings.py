"""Per-repository policy, stored in repositories.settings (JSON).

- watched_branches: glob patterns; failures on other branches are ignored (empty = every branch)
- ignored_workflows: workflow names or file paths (globs) whose failures are ignored
- max_risk: the riskiest patch that may be turned into a pull request from the UI
- daily_token_budget: LLM tokens this repository may use per UTC day (0 = no limit)
- auto_analyze: analyse new incidents automatically (null = follow AUTO_ANALYZE)
"""

import fnmatch
import uuid
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import LLMUsage, Repository

RISK_ORDER = {"low": 0, "medium": 1, "high": 2}


class RepoSettings(BaseModel):
    watched_branches: list[str] = Field(default_factory=list, max_length=50)
    ignored_workflows: list[str] = Field(default_factory=list, max_length=50)
    max_risk: Literal["low", "medium", "high"] = "high"
    daily_token_budget: int = Field(default=0, ge=0, le=100_000_000)
    auto_analyze: bool | None = None


def settings_of(repo: Repository) -> RepoSettings:
    known = {k: v for k, v in (repo.settings or {}).items() if k in RepoSettings.model_fields}
    try:
        return RepoSettings.model_validate(known)
    except ValueError:
        return RepoSettings()


def _matches(value: str | None, patterns: list[str]) -> bool:
    return bool(value) and any(fnmatch.fnmatchcase(value or "", p.strip()) for p in patterns if p.strip())


def skip_reason(
    settings: RepoSettings, branch: str | None, workflow_name: str, workflow_path: str | None
) -> str | None:
    """Why a run on this branch / workflow should be ignored, or None to process it."""
    if settings.watched_branches and not _matches(branch, settings.watched_branches):
        return f"branch {branch!r} is not watched"
    if _matches(workflow_name, settings.ignored_workflows) or _matches(workflow_path, settings.ignored_workflows):
        return f"workflow {workflow_name!r} is ignored"
    return None


def risk_allowed(settings: RepoSettings, risk: str | None) -> bool:
    return RISK_ORDER.get(risk or "high", 2) <= RISK_ORDER[settings.max_risk]


def tokens_today(session: Session, repository_id: uuid.UUID) -> int:
    start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    used = session.scalar(
        select(func.coalesce(func.sum(LLMUsage.tokens), 0)).where(
            LLMUsage.repository_id == repository_id, LLMUsage.created_at >= start
        )
    )
    return int(used or 0)


def budget_exceeded(session: Session, repo: Repository) -> str | None:
    """A message if the repository has used its daily LLM budget, else None."""
    budget = settings_of(repo).daily_token_budget
    if not budget:
        return None
    used = tokens_today(session, repo.id)
    if used < budget:
        return None
    return (
        f"{repo.full_name} has used its daily LLM budget ({used:,} of {budget:,} tokens). "
        "It resets at midnight UTC, or raise it in the repository settings."
    )
