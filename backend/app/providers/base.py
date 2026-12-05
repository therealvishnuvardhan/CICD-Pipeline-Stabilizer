"""Provider-agnostic interfaces. GitHub is implemented first (Phase 1); GitLab etc. later.

Every CI system the stabilizer supports implements CIProvider; every code host implements
VCSProvider. The agent and services only ever talk to these interfaces.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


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


@dataclass(frozen=True)
class JobInfo:
    job_id: int
    name: str
    conclusion: str | None
    failed_step: str | None


class CIProvider(Protocol):
    def get_run(self, repo: RepoRef, run_id: int) -> RunInfo: ...
    def get_failed_jobs(self, repo: RepoRef, run_id: int) -> list[JobInfo]: ...
    def get_job_log(self, repo: RepoRef, job_id: int) -> str: ...
    def get_workflow_file(self, repo: RepoRef, path: str, ref: str) -> str: ...
    def get_last_green_run(self, repo: RepoRef, workflow_name: str, branch: str) -> RunInfo | None: ...
    def rerun_job(self, repo: RepoRef, job_id: int) -> None: ...


class VCSProvider(Protocol):
    def read_file(self, repo: RepoRef, path: str, ref: str) -> str: ...
    def search_code(self, repo: RepoRef, query: str) -> list[str]: ...
    def get_commit_diff(self, repo: RepoRef, sha: str) -> str: ...
    def create_branch(self, repo: RepoRef, branch: str, from_sha: str) -> None: ...
    def commit_files(self, repo: RepoRef, branch: str, files: dict[str, str], message: str) -> str: ...
    def create_pull_request(self, repo: RepoRef, head: str, base: str, title: str, body: str) -> str: ...
