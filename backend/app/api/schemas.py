"""API response and request models."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class RepositoryOut(ORM):
    id: uuid.UUID
    provider: str
    owner: str
    name: str
    full_name: str
    default_branch: str
    enabled: bool
    installation_id: int | None
    created_at: datetime
    open_incidents: int = 0


class RepositoryCreate(BaseModel):
    repo: str  # "owner/name" or a GitHub URL


class RepositoryUpdate(BaseModel):
    enabled: bool | None = None


class AnalyzeUrlRequest(BaseModel):
    url: str


class RunOut(ORM):
    id: uuid.UUID
    provider_run_id: int
    run_attempt: int
    workflow_name: str
    workflow_path: str | None
    commit_sha: str
    branch: str | None
    conclusion: str | None
    url: str | None
    started_at: datetime | None


class FailureOut(ORM):
    id: uuid.UUID
    job_name: str
    job_url: str | None
    step_name: str | None
    primary_error: str | None
    error_signature: str | None
    category_hint: str | None
    redactions: int
    created_at: datetime
    has_log: bool
    run: RunOut


class FailureDetailOut(FailureOut):
    excerpt: list[dict[str, Any] | None]


class PatchOut(ORM):
    id: uuid.UUID
    version: int
    diff: str
    rationale: dict[str, Any]
    risk_level: str | None
    files_changed: list[str]
    validation_status: str
    validation_output: str | None
    model: str | None
    prompt_version: str | None
    tokens_used: int | None
    created_at: datetime


class IncidentSummary(ORM):
    id: uuid.UUID
    status: str
    category: str | None
    confidence: float | None
    summary: str | None
    occurrences: int
    created_at: datetime
    last_seen_at: datetime
    repository: RepositoryOut
    latest_failure: FailureOut | None = None


class IncidentDetail(IncidentSummary):
    root_cause: str | None
    analysis: dict[str, Any] | None = None
    failures: list[FailureDetailOut]
    patches: list[PatchOut] = []


class IncidentPage(BaseModel):
    items: list[IncidentSummary]
    total: int


class Stats(BaseModel):
    open_incidents: int
    awaiting_review: int
    total_incidents: int
    repositories: int
    by_category: dict[str, int]
    by_status: dict[str, int]
