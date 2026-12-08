"""GitHub implementation of the CI and VCS provider interfaces."""

import base64
import io
import re
import time
import zipfile
from collections.abc import Callable
from datetime import datetime
from typing import Any

import httpx

from app.config import get_settings
from app.log import get_logger
from app.providers.base import JobInfo, RepoRef, RunInfo
from app.providers.github.auth import get_token

log = get_logger(__name__)

RUN_URL_RE = re.compile(
    r"^https?://github\.com/(?P<owner>[\w.-]+)/(?P<name>[\w.-]+)/actions/runs/(?P<run_id>\d+)"
    r"(?:/(?:job|attempts)/(?P<sub>\d+))?/?(?:[?#].*)?$"
)
REPO_RE = re.compile(r"^(?:https?://github\.com/)?(?P<owner>[\w.-]+)/(?P<name>[\w.-]+?)(?:\.git)?/?$")


REPORT_ARTIFACT = re.compile(r"junit|test|report|results", re.IGNORECASE)
MAX_REPORT_ARTIFACT_BYTES = 20_000_000  # compressed artifact size
MAX_REPORT_BYTES = 10_000_000  # uncompressed XML read per run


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
    def __init__(
        self,
        installation_id: int | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._installation_id = installation_id
        self._sleep = sleep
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

    @staticmethod
    def _check(res: httpx.Response) -> httpx.Response:
        if res.status_code >= 400:
            try:
                body = res.json()
                message = body.get("message", res.text)
                if errors := body.get("errors"):
                    message += f" {errors}"
            except ValueError:
                message = res.text[:200]
            raise GitHubError(res.status_code, message)
        return res

    @staticmethod
    def _rate_limited(res: httpx.Response) -> bool:
        if res.status_code == 429:
            return True
        if res.status_code == 403:
            return res.headers.get("x-ratelimit-remaining") == "0" or "rate limit" in res.text.lower()
        return False

    @staticmethod
    def _wait_seconds(res: httpx.Response | None, attempt: int) -> float:
        if res is not None:
            if (after := res.headers.get("retry-after")) and after.isdigit():
                return min(float(after), 60.0)
            if (reset := res.headers.get("x-ratelimit-reset")) and reset.isdigit():
                return min(max(float(reset) - time.time(), 1.0), 60.0)
        return min(2.0**attempt, 30.0)

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """One API call with retries: rate limits for any method (the request was not processed), server
        errors and network errors only for reads (a repeated POST could create things twice)."""
        retries = get_settings().github_max_retries
        safe = method in {"GET", "HEAD"}
        for attempt in range(retries + 1):
            try:
                res = self._http.request(method, path, **kwargs)
            except httpx.TransportError as exc:
                if not safe or attempt == retries:
                    raise
                log.warning("github.retry", path=path, attempt=attempt + 1, error=str(exc)[:200])
                self._sleep(self._wait_seconds(None, attempt))
                continue
            retryable = self._rate_limited(res) or (safe and res.status_code in {500, 502, 503, 504})
            if not retryable or attempt == retries:
                return self._check(res)
            log.warning("github.retry", path=path, attempt=attempt + 1, status=res.status_code)
            self._sleep(self._wait_seconds(res, attempt))
        raise AssertionError("unreachable")

    def _get(self, path: str, **params: Any) -> httpx.Response:
        return self._request("GET", path, params=params or None)

    def _send(self, method: str, path: str, body: dict[str, Any] | None = None) -> httpx.Response:
        return self._request(method, path, json=body)

    # --- repositories ---------------------------------------------------------------------------

    def get_repo(self, repo: RepoRef) -> dict[str, Any]:
        data: dict[str, Any] = self._get(f"/repos/{repo.full_name}").json()
        return data

    def list_accessible_repos(self, limit: int = 300) -> list[dict[str, Any]]:
        """Repositories this token (or GitHub App installation) can access, most recently pushed first."""
        repos: list[dict[str, Any]] = []
        page = 1
        while len(repos) < limit:
            if self._installation_id:
                batch = self._get("/installation/repositories", per_page=100, page=page).json()["repositories"]
            else:
                batch = self._get(
                    "/user/repos",
                    per_page=100,
                    page=page,
                    sort="pushed",
                    affiliation="owner,collaborator,organization_member",
                ).json()
            repos.extend(batch)
            if len(batch) < 100:
                break
            page += 1
        return [
            {
                "full_name": r["full_name"],
                "description": r.get("description"),
                "private": bool(r.get("private")),
                "archived": bool(r.get("archived")),
                "default_branch": r.get("default_branch") or "main",
                "language": r.get("language"),
                "pushed_at": r.get("pushed_at"),
                "html_url": r.get("html_url"),
            }
            for r in repos[:limit]
        ]

    def download_archive(self, repo: RepoRef, ref: str) -> bytes:
        """The repository tree at `ref` as a tar.gz (redirects to codeload, which accepts the signed URL)."""
        return self._request("GET", f"/repos/{repo.full_name}/tarball/{ref}", timeout=120).content

    def list_workflows(self, full_name: str) -> list[str]:
        """Active GitHub Actions workflow files of a repository (e.g. ".github/workflows/ci.yml").

        GitHub's own managed workflows (Pages deploys, Dependabot, Copilot) live under "dynamic/" and are
        skipped: they are not the project's pipeline.
        """
        data = self._get(f"/repos/{full_name}/actions/workflows", per_page=100).json()
        return [
            w["path"]
            for w in data.get("workflows", [])
            if w.get("state") == "active" and not str(w.get("path", "")).startswith("dynamic/")
        ]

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

    # --- write side (Phase 3) --------------------------------------------------------------------

    def get_branch_head(self, repo: RepoRef, branch: str) -> str:
        data = self._get(f"/repos/{repo.full_name}/git/ref/heads/{branch}").json()
        return str(data["object"]["sha"])

    def commit_files(self, repo: RepoRef, base_sha: str, files: dict[str, str], message: str) -> str:
        """Create one commit on top of `base_sha` containing `files` (path -> full content). Returns its sha."""
        base_tree = self._get(f"/repos/{repo.full_name}/git/commits/{base_sha}").json()["tree"]["sha"]
        tree = self._send(
            "POST",
            f"/repos/{repo.full_name}/git/trees",
            {
                "base_tree": base_tree,
                "tree": [{"path": p, "mode": "100644", "type": "blob", "content": c} for p, c in files.items()],
            },
        ).json()["sha"]
        commit = self._send(
            "POST", f"/repos/{repo.full_name}/git/commits", {"message": message, "tree": tree, "parents": [base_sha]}
        ).json()
        return str(commit["sha"])

    def set_branch(self, repo: RepoRef, branch: str, sha: str) -> None:
        """Point `branch` at `sha`, creating it if needed. Only ever used for the tool's own fix branches."""
        try:
            self._send("POST", f"/repos/{repo.full_name}/git/refs", {"ref": f"refs/heads/{branch}", "sha": sha})
        except GitHubError as exc:
            if exc.status != 422:  # 422 = already exists
                raise
            self._send("PATCH", f"/repos/{repo.full_name}/git/refs/heads/{branch}", {"sha": sha, "force": True})

    def delete_branch(self, repo: RepoRef, branch: str) -> None:
        """Remove one of the tool's own branches (e.g. a temporary validation branch)."""
        try:
            self._send("DELETE", f"/repos/{repo.full_name}/git/refs/heads/{branch}")
        except GitHubError as exc:
            if exc.status not in {404, 422}:  # already gone
                raise

    def find_open_pull_request(self, repo: RepoRef, head_branch: str) -> dict[str, Any] | None:
        prs = self._get(f"/repos/{repo.full_name}/pulls", head=f"{repo.owner}:{head_branch}", state="open").json()
        return prs[0] if prs else None

    def create_pull_request(self, repo: RepoRef, head: str, base: str, title: str, body: str) -> dict[str, Any]:
        data: dict[str, Any] = self._send(
            "POST",
            f"/repos/{repo.full_name}/pulls",
            {"head": head, "base": base, "title": title, "body": body, "maintainer_can_modify": True},
        ).json()
        return data

    def update_pull_request(self, repo: RepoRef, number: int, title: str, body: str) -> dict[str, Any]:
        data: dict[str, Any] = self._send(
            "PATCH", f"/repos/{repo.full_name}/pulls/{number}", {"title": title, "body": body}
        ).json()
        return data

    def add_labels(self, repo: RepoRef, number: int, labels: list[str]) -> None:
        self._send("POST", f"/repos/{repo.full_name}/issues/{number}/labels", {"labels": labels})

    def get_pull_request(self, repo: RepoRef, number: int) -> dict[str, Any]:
        data: dict[str, Any] = self._get(f"/repos/{repo.full_name}/pulls/{number}").json()
        return data

    def get_check_runs(self, repo: RepoRef, sha: str) -> list[dict[str, Any]]:
        """CI results for a commit. Uses the Checks API (all CI systems) when the token may read it, else
        the Actions API (GitHub Actions only), which works with a token that has just Actions: read."""
        try:
            data = self._get(f"/repos/{repo.full_name}/commits/{sha}/check-runs", per_page=100).json()
            return [
                {"name": c["name"], "status": c["status"], "conclusion": c.get("conclusion")}
                for c in data.get("check_runs", [])
            ]
        except GitHubError as exc:
            if exc.status not in {403, 404}:
                raise
        runs = self._get(f"/repos/{repo.full_name}/actions/runs", head_sha=sha, per_page=100).json()
        latest: dict[str, dict[str, Any]] = {}
        for r in runs.get("workflow_runs", []):  # newest first; keep the latest attempt per workflow
            latest.setdefault(r["name"], {"name": r["name"], "status": r["status"], "conclusion": r.get("conclusion")})
        return list(latest.values())

    def rerun_failed_jobs(self, repo: RepoRef, run_id: int) -> None:
        self._send("POST", f"/repos/{repo.full_name}/actions/runs/{run_id}/rerun-failed-jobs")

    def get_test_reports(self, repo: RepoRef, run_id: int) -> list[tuple[str, str]]:
        """JUnit XML files from the run's artifacts whose name suggests test results (junit, test, report)."""
        data = self._get(f"/repos/{repo.full_name}/actions/runs/{run_id}/artifacts", per_page=50).json()
        reports: list[tuple[str, str]] = []
        budget = MAX_REPORT_BYTES
        for a in data.get("artifacts", []):
            if a.get("expired") or not REPORT_ARTIFACT.search(a.get("name", "")):
                continue
            if a.get("size_in_bytes", 0) > MAX_REPORT_ARTIFACT_BYTES:
                continue
            raw = self._get(f"/repos/{repo.full_name}/actions/artifacts/{a['id']}/zip").content
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                for info in zf.infolist():
                    if not info.filename.endswith(".xml") or info.file_size > budget:
                        continue
                    text = zf.read(info).decode("utf-8", "replace")
                    if "<testsuite" in text:
                        reports.append((a["name"], text))
                        budget -= info.file_size
        return reports
