"""An in-memory provider standing in for GitHub in tests."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.providers.base import JobInfo, RepoRef, RunInfo
from app.providers.github.client import GitHubError


@dataclass
class FakeProvider:
    runs: dict[int, RunInfo] = field(default_factory=dict)
    jobs: dict[int, list[JobInfo]] = field(default_factory=dict)
    logs: dict[int, str] = field(default_factory=dict)
    files: dict[str, str] = field(default_factory=dict)
    commit_diffs: dict[str, str] = field(default_factory=dict)
    log_requests: int = 0

    def add_failed_run(self, run_id: int, log: str, job_name: str = "test", attempt: int = 1, sha: str = "abc") -> None:
        self.runs[run_id] = RunInfo(
            run_id=run_id,
            run_attempt=attempt,
            workflow_name="CI",
            commit_sha=sha,
            branch="main",
            status="completed",
            conclusion="failure",
            url=f"https://github.com/octo/app/actions/runs/{run_id}",
            started_at=datetime(2026, 12, 5, tzinfo=UTC),
            workflow_path=".github/workflows/ci.yml",
        )
        job_id = run_id * 10
        self.jobs[run_id] = [JobInfo(job_id, job_name, "failure", "Test", f"https://github.com/x/job/{job_id}")]
        self.logs[job_id] = log

    # CIProvider
    def get_run(self, repo: RepoRef, run_id: int) -> RunInfo:
        if run_id not in self.runs:
            raise GitHubError(404, "Not Found")
        return self.runs[run_id]

    def list_failed_runs(self, repo: RepoRef, created_after: datetime, per_page: int = 30) -> list[RunInfo]:
        return list(self.runs.values())

    def get_failed_jobs(self, repo: RepoRef, run_id: int) -> list[JobInfo]:
        return self.jobs.get(run_id, [])

    def get_job_log(self, repo: RepoRef, job_id: int) -> str:
        self.log_requests += 1
        return self.logs[job_id]

    def get_last_green_run(self, repo: RepoRef, workflow_path: str, branch: str) -> RunInfo | None:
        return None

    # VCSProvider
    def get_repo(self, repo: RepoRef) -> dict[str, Any]:
        return {"full_name": repo.full_name, "default_branch": "main"}

    def read_file(self, repo: RepoRef, path: str, ref: str) -> str:
        if path not in self.files:
            raise GitHubError(404, "Not Found")
        return self.files[path]

    def list_dir(self, repo: RepoRef, path: str, ref: str) -> list[dict[str, Any]]:
        prefix = path.strip("/") + "/" if path.strip("/") else ""
        names = {p[len(prefix) :].split("/")[0] for p in self.files if p.startswith(prefix)}
        return [{"path": prefix + n, "type": "file" if prefix + n in self.files else "dir", "size": 0} for n in names]

    def get_tree(self, repo: RepoRef, ref: str) -> list[str]:
        return sorted(self.files)

    def get_commit_diff(self, repo: RepoRef, sha: str) -> str:
        return self.commit_diffs.get(sha, "")

    def compare(self, repo: RepoRef, base: str, head: str) -> str:
        return ""

    def close(self) -> None:
        pass
