"""An in-memory provider standing in for GitHub in tests."""

import io
import tarfile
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
    # write side
    ref_files: dict[str, dict[str, str]] = field(default_factory=dict)  # per-ref overrides of `files`
    commits: dict[str, dict[str, Any]] = field(default_factory=dict)
    branches: dict[str, str] = field(default_factory=dict)
    pulls: dict[int, dict[str, Any]] = field(default_factory=dict)
    check_runs: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    reruns: list[int] = field(default_factory=list)
    deleted_branches: list[str] = field(default_factory=list)
    test_reports: dict[int, list[tuple[str, str]]] = field(default_factory=dict)  # run id -> JUnit XML

    def add_failed_run(
        self,
        run_id: int,
        log: str,
        job_name: str = "test",
        attempt: int = 1,
        sha: str = "abc",
        step_name: str = "Test",
    ) -> None:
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
        self.jobs[run_id] = [JobInfo(job_id, job_name, "failure", step_name, f"https://github.com/x/job/{job_id}")]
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
        files = self.ref_files.get(ref, self.files)
        if path not in files:
            raise GitHubError(404, "Not Found")
        return files[path]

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

    def download_archive(self, repo: RepoRef, ref: str) -> bytes:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            for path, content in self.ref_files.get(ref, self.files).items():
                data = content.encode()
                info = tarfile.TarInfo(f"{repo.owner}-{repo.name}-{ref[:7]}/{path}")
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        return buf.getvalue()

    def get_test_reports(self, repo: RepoRef, run_id: int) -> list[tuple[str, str]]:
        return list(self.test_reports.get(run_id, []))

    def rerun_failed_jobs(self, repo: RepoRef, run_id: int) -> None:
        self.reruns.append(run_id)

    # write side
    def get_branch_head(self, repo: RepoRef, branch: str) -> str:
        return self.branches.get(branch, f"head-{branch}")

    def commit_files(self, repo: RepoRef, base_sha: str, files: dict[str, str], message: str) -> str:
        sha = f"commit{len(self.commits) + 1}"
        self.commits[sha] = {"parent": base_sha, "files": dict(files), "message": message}
        return sha

    def set_branch(self, repo: RepoRef, branch: str, sha: str) -> None:
        self.branches[branch] = sha

    def delete_branch(self, repo: RepoRef, branch: str) -> None:
        self.branches.pop(branch, None)
        self.deleted_branches.append(branch)

    def find_open_pull_request(self, repo: RepoRef, head_branch: str) -> dict[str, Any] | None:
        return next((p for p in self.pulls.values() if p["head"]["ref"] == head_branch and p["state"] == "open"), None)

    def create_pull_request(self, repo: RepoRef, head: str, base: str, title: str, body: str) -> dict[str, Any]:
        number = len(self.pulls) + 1
        self.pulls[number] = {
            "number": number,
            "html_url": f"https://github.com/{repo.full_name}/pull/{number}",
            "title": title,
            "body": body,
            "base": {"ref": base},
            "head": {"ref": head, "sha": self.branches.get(head)},
            "state": "open",
            "merged": False,
            "labels": [],
        }
        return self.pulls[number]

    def update_pull_request(self, repo: RepoRef, number: int, title: str, body: str) -> dict[str, Any]:
        pr = self.pulls[number]
        pr.update({"title": title, "body": body})
        pr["head"]["sha"] = self.branches.get(pr["head"]["ref"])
        return pr

    def add_labels(self, repo: RepoRef, number: int, labels: list[str]) -> None:
        self.pulls[number]["labels"].extend(labels)

    def get_pull_request(self, repo: RepoRef, number: int) -> dict[str, Any]:
        return self.pulls[number]

    def get_check_runs(self, repo: RepoRef, sha: str) -> list[dict[str, Any]]:
        return self.check_runs.get(sha, [])

    def close(self) -> None:
        pass
