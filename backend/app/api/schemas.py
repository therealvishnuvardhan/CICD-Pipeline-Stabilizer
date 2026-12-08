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
    settings: dict[str, Any] = {}  # per-repository policy (app/services/repo_settings.py)


class GitHubRepoOut(BaseModel):
    full_name: str
    description: str | None
    private: bool
    archived: bool
    default_branch: str
    language: str | None
    pushed_at: str | None
    html_url: str | None
    connected_id: uuid.UUID | None = None  # set when this repository is already connected
    enabled: bool = False
    # GitHub Actions workflow files; None when they could not be read (e.g. no Actions permission)
    workflows: list[str] | None = None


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
    files: list[dict[str, Any]] = []
    status: str
    validation_status: str
    validation_output: str | None
    model: str | None
    prompt_version: str | None
    tokens_used: int | None
    created_at: datetime


class PullRequestOut(ORM):
    id: uuid.UUID
    patch_id: uuid.UUID
    provider_pr_number: int
    url: str
    branch: str
    base_branch: str | None
    head_sha: str | None
    ci_status: str | None
    checks: dict[str, Any]
    state: str
    merged: bool
    created_at: datetime
    closed_at: datetime | None


class ApprovalOut(ORM):
    id: uuid.UUID
    patch_id: uuid.UUID | None
    actor: str
    decision: str
    feedback: str | None
    edited_diff: str | None
    created_at: datetime


class AuditOut(ORM):
    id: uuid.UUID
    created_at: datetime
    actor: str
    action: str
    target: str | None
    details: dict[str, Any]


class IncidentSummary(ORM):
    id: uuid.UUID
    status: str
    category: str | None
    confidence: float | None
    summary: str | None
    occurrences: int
    created_at: datetime
    last_seen_at: datetime
    outcome: str | None = None
    resolved_at: datetime | None = None
    repository: RepositoryOut
    latest_failure: FailureOut | None = None


class IncidentDetail(IncidentSummary):
    root_cause: str | None
    analysis: dict[str, Any] | None = None
    failures: list[FailureDetailOut]
    patches: list[PatchOut] = []
    pull_requests: list[PullRequestOut] = []
    approvals: list[ApprovalOut] = []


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
