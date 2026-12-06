"""Provider-agnostic interfaces. GitHub is implemented first (Phase 1); GitLab etc. later.

Every CI system the stabilizer supports implements CIProvider; every code host implements
VCSProvider. The agent and services only ever talk to these interfaces.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol


@dataclass(frozen=True)
class RepoRef:
    provider: str
    owner: str
    name: str

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"


@dataclass(frozen=True)
class RunInfo:
    run_id: int
    run_attempt: int
    workflow_name: str
    commit_sha: str
    branch: str | None
    status: str
    conclusion: str | None
    url: str | None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    workflow_path: str | None = None  # e.g. .github/workflows/ci.yml


@dataclass(frozen=True)
class JobInfo:
    job_id: int
    name: str
    conclusion: str | None
    failed_step: str | None
    url: str | None = None


class CIProvider(Protocol):
    def get_run(self, repo: RepoRef, run_id: int) -> RunInfo: ...
    def list_failed_runs(self, repo: RepoRef, created_after: datetime, per_page: int = 30) -> list[RunInfo]: ...
    def get_failed_jobs(self, repo: RepoRef, run_id: int) -> list[JobInfo]: ...
    def get_job_log(self, repo: RepoRef, job_id: int) -> str: ...
    def get_last_green_run(self, repo: RepoRef, workflow_path: str, branch: str) -> RunInfo | None: ...


class VCSProvider(Protocol):
    def get_repo(self, repo: RepoRef) -> dict[str, Any]: ...
    def read_file(self, repo: RepoRef, path: str, ref: str) -> str: ...
    def list_dir(self, repo: RepoRef, path: str, ref: str) -> list[dict[str, Any]]: ...
    def get_tree(self, repo: RepoRef, ref: str) -> list[str]: ...
    def get_commit_diff(self, repo: RepoRef, sha: str) -> str: ...
    def compare(self, repo: RepoRef, base: str, head: str) -> str: ...

    # Write side (create_branch, commit_files, create_pull_request) arrives in Phase 3.


class Provider(CIProvider, VCSProvider, Protocol):
    """What the ingestion service and the agent need from one code host."""

    def close(self) -> None: ...
