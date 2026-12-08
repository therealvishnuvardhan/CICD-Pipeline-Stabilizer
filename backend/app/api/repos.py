"""Repositories: connect, list, enable/disable, and analyse a run by URL."""

import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.schemas import AnalyzeUrlRequest, GitHubRepoOut, RepositoryCreate, RepositoryOut, RepositoryUpdate
from app.auth import current_actor
from app.db.models import AuditLog, Incident, Repository
from app.db.session import get_db
from app.log import get_logger
from app.providers import get_provider
from app.providers.github.client import GitHubClient, GitHubError, parse_repo, parse_run_url
from app.services.ingest import CLOSED_STATUSES, upsert_repository
from app.services.repo_settings import RepoSettings, settings_of, tokens_today

log = get_logger(__name__)

router = APIRouter(prefix="/api", tags=["repositories"])

RunEnqueuer = Callable[[str, str, str, int, int | None], None]


def get_run_enqueuer() -> RunEnqueuer:
    from workers.tasks import ingest_failed_run

    def enqueue(provider: str, owner: str, name: str, run_id: int, installation_id: int | None) -> None:
        ingest_failed_run.delay(provider, owner, name, run_id, installation_id)

    return enqueue


# Workflow lists per (repo, last push): adding a workflow is a push, so a new push_at invalidates the entry.
_WORKFLOW_CACHE: dict[tuple[str, str | None], tuple[float, list[str] | None]] = {}
_CACHE_LOCK = threading.Lock()
_CACHE_TTL = 600.0


def _workflows_for(client: GitHubClient, repos: list[dict[str, Any]]) -> dict[str, list[str] | None]:
    """Workflow files of each repository, fetched in parallel; None where GitHub refused (unknown)."""
    now = time.monotonic()
    result: dict[str, list[str] | None] = {}
    missing = []
    with _CACHE_LOCK:
        for r in repos:
            hit = _WORKFLOW_CACHE.get((r["full_name"], r.get("pushed_at")))
            if hit and now - hit[0] < _CACHE_TTL:
                result[r["full_name"]] = hit[1]
            else:
                missing.append(r)

    def fetch(r: dict[str, Any]) -> tuple[dict[str, Any], list[str] | None]:
        try:
            return r, client.list_workflows(r["full_name"])
        except GitHubError as exc:
            log.info("github.workflows_unreadable", repo=r["full_name"], status=exc.status)
            return r, None

    if missing:
        with ThreadPoolExecutor(max_workers=8) as pool:
            fetched = list(pool.map(fetch, missing))
        with _CACHE_LOCK:
            for r, workflows in fetched:
                result[r["full_name"]] = workflows
                if workflows is not None:
                    _WORKFLOW_CACHE[(r["full_name"], r.get("pushed_at"))] = (now, workflows)
    return result


@router.get("/github/repos", response_model=list[GitHubRepoOut])
def github_repos(db: Annotated[Session, Depends(get_db)]) -> list[GitHubRepoOut]:
    """Repositories the configured GitHub token can see, with their CI workflows, marked if already connected."""
    client = GitHubClient()
    try:
        available = client.list_accessible_repos()
        workflows = _workflows_for(client, available)
    except GitHubError as exc:
        code = status.HTTP_503_SERVICE_UNAVAILABLE if exc.status in {401, 403} else status.HTTP_502_BAD_GATEWAY
        raise HTTPException(code, f"Could not list repositories from GitHub: {exc}") from exc
    finally:
        client.close()
    connected = {
        r.full_name.lower(): r for r in db.scalars(select(Repository).where(Repository.provider == "github")).all()
    }
    out = []
    for r in available:
        repo = connected.get(r["full_name"].lower())
        out.append(
            GitHubRepoOut(
                **r,
                connected_id=repo.id if repo else None,
                enabled=bool(repo and repo.enabled),
                workflows=workflows.get(r["full_name"]),
            )
        )
    return out


def _out(db: Session, repo: Repository) -> RepositoryOut:
    open_count = db.scalar(
        select(func.count(Incident.id)).where(
            Incident.repository_id == repo.id, Incident.status.notin_([s.value for s in CLOSED_STATUSES])
        )
    )
    return RepositoryOut.model_validate(repo).model_copy(update={"open_incidents": open_count or 0})


@router.get("/repos", response_model=list[RepositoryOut])
def list_repos(db: Annotated[Session, Depends(get_db)]) -> list[RepositoryOut]:
    repos = db.scalars(select(Repository).order_by(Repository.owner, Repository.name)).all()
    return [_out(db, r) for r in repos]


@router.post(
    "/repos", response_model=RepositoryOut, status_code=status.HTTP_201_CREATED, dependencies=[Depends(current_actor)]
)
def connect_repo(body: RepositoryCreate, db: Annotated[Session, Depends(get_db)]) -> RepositoryOut:
    try:
        ref = parse_repo(body.repo)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    client = get_provider(ref.provider)
    try:
        info = client.get_repo(ref)
    except GitHubError as exc:
        detail = "Repository not found or not accessible with the configured GitHub token"
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{detail} ({exc.status})") from exc
    finally:
        client.close()
    repo = upsert_repository(db, ref, default_branch=info.get("default_branch"))
    repo.enabled = True
    db.commit()
    return _out(db, repo)


@router.patch("/repos/{repo_id}", response_model=RepositoryOut, dependencies=[Depends(current_actor)])
def update_repo(repo_id: uuid.UUID, body: RepositoryUpdate, db: Annotated[Session, Depends(get_db)]) -> RepositoryOut:
    repo = db.get(Repository, repo_id)
    if repo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Repository not found")
    if body.enabled is not None:
        repo.enabled = body.enabled
    db.commit()
    return _out(db, repo)


@router.get("/repos/{repo_id}/settings")
def get_repo_settings(repo_id: uuid.UUID, db: Annotated[Session, Depends(get_db)]) -> dict[str, Any]:
    repo = db.get(Repository, repo_id)
    if repo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Repository not found")
    return {"settings": settings_of(repo).model_dump(), "tokens_today": tokens_today(db, repo.id)}


@router.put("/repos/{repo_id}/settings", dependencies=[Depends(current_actor)])
def put_repo_settings(
    repo_id: uuid.UUID,
    body: RepoSettings,
    db: Annotated[Session, Depends(get_db)],
    actor: Annotated[str, Depends(current_actor)],
) -> dict[str, Any]:
    repo = db.get(Repository, repo_id)
    if repo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Repository not found")
    clean = body.model_copy(
        update={
            "watched_branches": [b.strip() for b in body.watched_branches if b.strip()],
            "ignored_workflows": [w.strip() for w in body.ignored_workflows if w.strip()],
        }
    )
    repo.settings = {**(repo.settings or {}), **clean.model_dump()}
    db.add(AuditLog(actor=actor, action="repo.settings", target=repo.full_name, details=clean.model_dump()))
    db.commit()
    return {"settings": clean.model_dump(), "tokens_today": tokens_today(db, repo.id)}


@router.post("/analyze-url", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(current_actor)])
def analyze_url(
    body: AnalyzeUrlRequest,
    db: Annotated[Session, Depends(get_db)],
    enqueue: Annotated[RunEnqueuer, Depends(get_run_enqueuer)],
) -> dict[str, str]:
    """Analyse any GitHub Actions run by URL. The repository is registered if it is new."""
    try:
        ref, run_id = parse_run_url(body.url)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    repo = upsert_repository(db, ref)
    if not repo.enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{ref.full_name} is disabled")
    db.commit()
    enqueue(ref.provider, ref.owner, ref.name, run_id, repo.installation_id)
    return {"status": "queued", "repo": ref.full_name, "run_id": str(run_id)}
