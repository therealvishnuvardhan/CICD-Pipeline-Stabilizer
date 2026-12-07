from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.providers.base import RepoRef
from app.providers.github.client import GitHubError
from app.services.ingest import ingest_run
from tests.fakes import FakeProvider
from tests.fixtures.github_logs import CASES


@pytest.fixture
def seeded(session_factory: sessionmaker[Session]) -> dict[str, Any]:
    gh = FakeProvider()
    gh.add_failed_run(1, CASES[0].log)
    gh.add_failed_run(2, CASES[1].log)
    with session_factory() as s:
        a = ingest_run(s, gh, RepoRef("github", "octo", "app"), 1)
        b = ingest_run(s, gh, RepoRef("github", "octo", "app"), 2)
    return {"assertion": str(a.created[0]), "import_error": str(b.created[0])}


def test_list_incidents(client: TestClient, seeded: dict[str, Any]) -> None:
    page = client.get("/api/incidents").json()
    assert page["total"] == 2
    item = page["items"][0]
    assert item["repository"]["full_name"] == "octo/app"
    assert item["latest_failure"]["run"]["workflow_name"] == "CI"


def test_filter_incidents_by_category(client: TestClient, seeded: dict[str, Any]) -> None:
    page = client.get("/api/incidents", params={"category": "dependency"}).json()
    assert [i["id"] for i in page["items"]] == [seeded["import_error"]]


def test_incident_detail_has_excerpt_and_log(client: TestClient, seeded: dict[str, Any]) -> None:
    detail = client.get(f"/api/incidents/{seeded['assertion']}").json()
    failure = detail["failures"][0]
    assert any(line and "assert 5 == 6" in line["text"] for line in failure["excerpt"])
    log = client.get(f"/api/failures/{failure['id']}/log")
    assert log.status_code == 200 and "Current runner version" in log.text


def test_unknown_incident_is_404(client: TestClient) -> None:
    assert client.get("/api/incidents/00000000-0000-0000-0000-000000000000").status_code == 404


def test_stats(client: TestClient, seeded: dict[str, Any]) -> None:
    stats = client.get("/api/stats").json()
    assert stats["open_incidents"] == 2 and stats["repositories"] == 1
    assert stats["by_category"] == {"code_bug": 1, "dependency": 1}


def test_repos_list_and_disable(client: TestClient, seeded: dict[str, Any]) -> None:
    repos = client.get("/api/repos").json()
    assert repos[0]["open_incidents"] == 2
    updated = client.patch(f"/api/repos/{repos[0]['id']}", json={"enabled": False}).json()
    assert updated["enabled"] is False


def test_connect_repo(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.api.repos

    monkeypatch.setattr(app.api.repos, "get_provider", lambda provider: FakeProvider())
    res = client.post("/api/repos", json={"repo": "https://github.com/octo/new-repo"})
    assert res.status_code == 201
    assert res.json()["full_name"] == "octo/new-repo"
    assert client.post("/api/repos", json={"repo": "not a repo"}).status_code == 422


def test_analyze_url_queues_run(client: TestClient, queued_runs: list[tuple[Any, ...]]) -> None:
    res = client.post("/api/analyze-url", json={"url": "https://github.com/octo/app/actions/runs/123/job/456"})
    assert res.status_code == 202
    assert queued_runs == [("github", "octo", "app", 123, None)]
    assert client.post("/api/analyze-url", json={"url": "https://example.com/x"}).status_code == 422


def test_github_repos_marks_connected_ones(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.api.repos

    class FakeClient:
        def list_accessible_repos(self) -> list[dict[str, object]]:
            return [
                {"full_name": f"octo/{n}", "description": None, "private": n == "secret", "archived": False,
                 "default_branch": "main", "language": "Python", "pushed_at": None, "html_url": None}
                for n in ("app", "secret", "notes", "locked")
            ]  # fmt: skip

        def list_workflows(self, full_name: str) -> list[str]:
            if full_name == "octo/locked":
                raise GitHubError(403, "forbidden")
            return [] if full_name == "octo/notes" else [".github/workflows/ci.yml"]

        def close(self) -> None:
            pass

    monkeypatch.setattr(app.api.repos, "GitHubClient", FakeClient)
    app.api.repos._WORKFLOW_CACHE.clear()
    monkeypatch.setattr(app.api.repos, "get_provider", lambda *_: FakeProviderForConnect())
    assert client.post("/api/repos", json={"repo": "Octo/App"}).status_code == 201

    repos = {r["full_name"]: r for r in client.get("/api/github/repos").json()}
    assert repos["octo/app"]["connected_id"] is not None and repos["octo/app"]["enabled"] is True
    assert repos["octo/secret"]["connected_id"] is None and repos["octo/secret"]["private"] is True
    assert repos["octo/app"]["workflows"] == [".github/workflows/ci.yml"]
    assert repos["octo/notes"]["workflows"] == []  # no pipeline: the UI hides it
    assert repos["octo/locked"]["workflows"] is None  # unknown: the UI keeps it


class FakeProviderForConnect:
    def get_repo(self, repo: object) -> dict[str, str]:
        return {"default_branch": "main"}

    def close(self) -> None:
        pass
