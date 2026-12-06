"""GitHub implementation of the CI and VCS provider interfaces (read side; writes arrive in Phase 3)."""

import base64
import re
from datetime import datetime
from typing import Any

import httpx

from app.config import get_settings
from app.providers.base import JobInfo, RepoRef, RunInfo
from app.providers.github.auth import get_token

RUN_URL_RE = re.compile(
    r"^https?://github\.com/(?P<owner>[\w.-]+)/(?P<name>[\w.-]+)/actions/runs/(?P<run_id>\d+)"
    r"(?:/(?:job|attempts)/(?P<sub>\d+))?/?(?:[?#].*)?$"
)
REPO_RE = re.compile(r"^(?:https?://github\.com/)?(?P<owner>[\w.-]+)/(?P<name>[\w.-]+?)(?:\.git)?/?$")


class GitHubError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(f"GitHub API {status}: {message}")
        self.status = status


def parse_run_url(url: str) -> tuple[RepoRef, int]:
    m = RUN_URL_RE.match(url.strip())
    if not m:
        raise ValueError("Expected a URL like https://github.com/<owner>/<repo>/actions/runs/<id>")
    return RepoRef("github", m["owner"], m["name"]), int(m["run_id"])


def parse_repo(value: str) -> RepoRef:
    m = REPO_RE.match(value.strip())
    if not m:
        raise ValueError("Expected <owner>/<repo> or a https://github.com/<owner>/<repo> URL")
    return RepoRef("github", m["owner"], m["name"])


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def run_info_from_payload(run: dict[str, Any]) -> RunInfo:
    return RunInfo(
        run_id=run["id"],
        run_attempt=run.get("run_attempt") or 1,
        workflow_name=run.get("name") or run.get("display_title") or "workflow",
        commit_sha=run.get("head_sha", ""),
        branch=run.get("head_branch"),
        status=run.get("status", ""),
        conclusion=run.get("conclusion"),
        url=run.get("html_url"),
        started_at=_dt(run.get("run_started_at") or run.get("created_at")),
        finished_at=_dt(run.get("updated_at")),
        workflow_path=run.get("path"),
    )


class GitHubClient:
    def __init__(self, installation_id: int | None = None, transport: httpx.BaseTransport | None = None):
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if token := get_token(installation_id):
            headers["Authorization"] = f"Bearer {token}"
        self._http = httpx.Client(
            base_url=get_settings().github_api_url,
            headers=headers,
            timeout=30,
            follow_redirects=True,  # log downloads redirect to blob storage; httpx drops auth cross-origin
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "GitHubClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _get(self, path: str, **params: Any) -> httpx.Response:
        res = self._http.get(path, params=params or None)
        if res.status_code >= 400:
            try:
                message = res.json().get("message", res.text)
            except ValueError:
                message = res.text[:200]
            raise GitHubError(res.status_code, message)
        return res

    # --- repositories ---------------------------------------------------------------------------

    def get_repo(self, repo: RepoRef) -> dict[str, Any]:
        data: dict[str, Any] = self._get(f"/repos/{repo.full_name}").json()
        return data

    # --- CI -------------------------------------------------------------------------------------

    def get_run(self, repo: RepoRef, run_id: int) -> RunInfo:
        return run_info_from_payload(self._get(f"/repos/{repo.full_name}/actions/runs/{run_id}").json())

    def list_failed_runs(self, repo: RepoRef, created_after: datetime, per_page: int = 30) -> list[RunInfo]:
        data = self._get(
            f"/repos/{repo.full_name}/actions/runs",
            status="failure",
            per_page=per_page,
            created=f">={created_after.strftime('%Y-%m-%dT%H:%M:%SZ')}",
        ).json()
        return [run_info_from_payload(r) for r in data.get("workflow_runs", [])]

    def get_failed_jobs(self, repo: RepoRef, run_id: int) -> list[JobInfo]:
        data = self._get(f"/repos/{repo.full_name}/actions/runs/{run_id}/jobs", filter="latest", per_page=100).json()
        jobs = []
        for job in data.get("jobs", []):
            if job.get("conclusion") not in {"failure", "timed_out"}:
                continue
            failed_step = next((s["name"] for s in job.get("steps", []) if s.get("conclusion") == "failure"), None)
            jobs.append(
                JobInfo(
                    job_id=job["id"],
                    name=job["name"],
                    conclusion=job.get("conclusion"),
                    failed_step=failed_step,
                    url=job.get("html_url"),
                )
            )
        return jobs

    def get_job_log(self, repo: RepoRef, job_id: int) -> str:
        return self._get(f"/repos/{repo.full_name}/actions/jobs/{job_id}/logs").text

    def get_last_green_run(self, repo: RepoRef, workflow_path: str, branch: str) -> RunInfo | None:
        workflow_file = workflow_path.rsplit("/", 1)[-1]
        data = self._get(
            f"/repos/{repo.full_name}/actions/workflows/{workflow_file}/runs",
            branch=branch,
            status="success",
            per_page=1,
        ).json()
        runs = data.get("workflow_runs", [])
        return run_info_from_payload(runs[0]) if runs else None

    # --- code -------------------------------------------------------------------------------------

    def read_file(self, repo: RepoRef, path: str, ref: str) -> str:
        data = self._get(f"/repos/{repo.full_name}/contents/{path.lstrip('/')}", ref=ref).json()
        if isinstance(data, list):
            raise GitHubError(400, f"{path} is a directory")
        return base64.b64decode(data.get("content", "")).decode("utf-8", errors="replace")

    def list_dir(self, repo: RepoRef, path: str, ref: str) -> list[dict[str, Any]]:
        data = self._get(f"/repos/{repo.full_name}/contents/{path.strip('/')}", ref=ref).json()
        items = data if isinstance(data, list) else [data]
        return [{"path": i["path"], "type": i["type"], "size": i.get("size", 0)} for i in items]

    def get_tree(self, repo: RepoRef, ref: str) -> list[str]:
        data = self._get(f"/repos/{repo.full_name}/git/trees/{ref}", recursive="1").json()
        return [i["path"] for i in data.get("tree", []) if i.get("type") == "blob"]

    def get_commit_diff(self, repo: RepoRef, sha: str) -> str:
        res = self._http.get(
            f"/repos/{repo.full_name}/commits/{sha}", headers={"Accept": "application/vnd.github.diff"}
        )
        if res.status_code >= 400:
            raise GitHubError(res.status_code, res.text[:200])
        return res.text

    def compare(self, repo: RepoRef, base: str, head: str) -> str:
        res = self._http.get(
            f"/repos/{repo.full_name}/compare/{base}...{head}", headers={"Accept": "application/vnd.github.diff"}
        )
        if res.status_code >= 400:
            raise GitHubError(res.status_code, res.text[:200])
        return res.text
