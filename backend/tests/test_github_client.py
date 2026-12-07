import base64

import httpx
import pytest

from app.providers.base import RepoRef
from app.providers.github.client import GitHubClient, GitHubError, parse_repo, parse_run_url

REPO = RepoRef("github", "octo", "app")


def handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/repos/octo/app/actions/runs/5":
        return httpx.Response(200, json={
            "id": 5, "run_attempt": 2, "name": "CI", "head_sha": "abc", "head_branch": "main", "status": "completed",
            "conclusion": "failure", "html_url": "https://github.com/octo/app/actions/runs/5",
            "path": ".github/workflows/ci.yml", "run_started_at": "2026-12-05T10:00:00Z",
        })  # fmt: skip
    if path == "/repos/octo/app/actions/runs/5/jobs":
        assert request.url.params["filter"] == "latest"
        return httpx.Response(200, json={"jobs": [
            {"id": 9, "name": "test", "conclusion": "failure", "html_url": "u",
             "steps": [{"name": "Checkout", "conclusion": "success"}, {"name": "Test", "conclusion": "failure"}]},
            {"id": 10, "name": "lint", "conclusion": "success", "steps": []},
        ]})  # fmt: skip
    if path == "/repos/octo/app/actions/jobs/9/logs":
        return httpx.Response(302, headers={"Location": "https://blob.example.com/log.txt"})
    if request.url.host == "blob.example.com":
        assert "Authorization" not in request.headers  # token must not leak to the blob host
        return httpx.Response(200, text="the log")
    if path == "/repos/octo/app/contents/src/a.py":
        return httpx.Response(200, json={"content": base64.b64encode(b"print(1)\n").decode()})
    return httpx.Response(404, json={"message": "Not Found"})


@pytest.fixture
def gh(monkeypatch: pytest.MonkeyPatch) -> GitHubClient:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test")
    from app.config import get_settings

    get_settings.cache_clear()
    return GitHubClient(transport=httpx.MockTransport(handler))


def test_get_run(gh: GitHubClient) -> None:
    run = gh.get_run(REPO, 5)
    assert (run.run_id, run.run_attempt, run.workflow_path) == (5, 2, ".github/workflows/ci.yml")


def test_failed_jobs_only_and_failed_step(gh: GitHubClient) -> None:
    jobs = gh.get_failed_jobs(REPO, 5)
    assert [(j.name, j.failed_step) for j in jobs] == [("test", "Test")]


def test_job_log_follows_redirect_without_leaking_token(gh: GitHubClient) -> None:
    assert gh.get_job_log(REPO, 9) == "the log"


def test_read_file(gh: GitHubClient) -> None:
    assert gh.read_file(REPO, "src/a.py", "abc") == "print(1)\n"


def test_errors_raise(gh: GitHubClient) -> None:
    with pytest.raises(GitHubError) as err:
        gh.get_run(REPO, 999)
    assert err.value.status == 404


def test_parse_urls() -> None:
    assert parse_run_url("https://github.com/octo/app/actions/runs/42/job/7") == (REPO, 42)
    assert parse_repo("octo/app") == REPO
    assert parse_repo("https://github.com/octo/app.git") == REPO
    with pytest.raises(ValueError):
        parse_run_url("https://gitlab.com/x")


def test_commit_branch_and_pull_request(monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test")
    from app.config import get_settings

    get_settings.cache_clear()
    calls: list[tuple[str, str, dict[str, object] | None]] = []

    def write_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.path, body))
        path, method = request.url.path, request.method
        if path == "/repos/octo/app/git/commits/base1":
            return httpx.Response(200, json={"tree": {"sha": "tree0"}})
        if method == "POST" and path == "/repos/octo/app/git/trees":
            return httpx.Response(201, json={"sha": "tree1"})
        if method == "POST" and path == "/repos/octo/app/git/commits":
            return httpx.Response(201, json={"sha": "commit1"})
        if method == "POST" and path == "/repos/octo/app/git/refs":
            return httpx.Response(422, json={"message": "Reference already exists"})
        if method == "PATCH" and path == "/repos/octo/app/git/refs/heads/stabilizer/fix-1":
            return httpx.Response(200, json={})
        return httpx.Response(404, json={"message": "Not Found"})

    with GitHubClient(transport=httpx.MockTransport(write_handler)) as client:
        sha = client.commit_files(REPO, "base1", {"a.py": "x = 1\n"}, "fix: a")
        client.set_branch(REPO, "stabilizer/fix-1", sha)

    assert sha == "commit1"
    tree_body = calls[1][2]
    assert tree_body == {
        "base_tree": "tree0",
        "tree": [{"path": "a.py", "mode": "100644", "type": "blob", "content": "x = 1\n"}],
    }
    assert calls[2][2] == {"message": "fix: a", "tree": "tree1", "parents": ["base1"]}
    # the branch existed already (422), so it is moved instead
    assert calls[-1] == ("PATCH", "/repos/octo/app/git/refs/heads/stabilizer/fix-1", {"sha": "commit1", "force": True})


def test_check_runs_fall_back_to_actions_when_checks_permission_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "github_pat_test")
    from app.config import get_settings

    get_settings.cache_clear()

    def checks_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/check-runs"):
            return httpx.Response(403, json={"message": "Resource not accessible by personal access token"})
        if request.url.path == "/repos/octo/app/actions/runs":
            assert request.url.params["head_sha"] == "s1"
            return httpx.Response(200, json={"workflow_runs": [
                {"name": "CI", "status": "completed", "conclusion": "success"},
                {"name": "CI", "status": "completed", "conclusion": "failure"},  # older attempt
                {"name": "Lint", "status": "in_progress", "conclusion": None},
            ]})  # fmt: skip
        return httpx.Response(404, json={"message": "Not Found"})

    with GitHubClient(transport=httpx.MockTransport(checks_handler)) as client:
        assert client.get_check_runs(REPO, "s1") == [
            {"name": "CI", "status": "completed", "conclusion": "success"},
            {"name": "Lint", "status": "in_progress", "conclusion": None},
        ]


def test_list_workflows_skips_github_managed_and_disabled() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"total_count": 3, "workflows": [
            {"path": ".github/workflows/ci.yml", "state": "active"},
            {"path": ".github/workflows/old.yml", "state": "disabled_manually"},
            {"path": "dynamic/pages/pages-build-deployment", "state": "active"},
        ]})  # fmt: skip

    client = GitHubClient(transport=httpx.MockTransport(handler))
    assert client.list_workflows("octo/app") == [".github/workflows/ci.yml"]
