# CI/CD Pipeline Stabilizer

An agentic AI tool that watches CI pipelines, diagnoses failures, proposes a fix patch, and —
after you approve it in the UI — commits it to a branch and opens a pull request.

Full plan: [docs/CICD_Pipeline_Stabilizer_Plan.pdf](docs/CICD_Pipeline_Stabilizer_Plan.pdf)

**Status: Phase 2 done.**

| Phase | What works |
|---|---|
| 0 Foundations | Docker stack, signed GitHub webhooks, Redis queue, workers, database |
| 1 Detection & triage | Failed runs are fetched from GitHub (webhook, polling fallback, or "analyse by URL"); logs are cleaned, **secrets redacted**, the failing step and error lines extracted; repeat failures are grouped into one incident; live UI for incidents and repositories |
| 2 Agent | A LangGraph agent on Gemini classifies the failure, reads the repository with tools, writes a minimal patch and checks that it applies (retrying with the error if not). Infra/flaky failures get a recommendation instead of a patch. Eval set + runner |
| 3 Next | Approve in the UI, then branch, commit and pull request |

## Stack

| Part | Tech |
|---|---|
| API | Python 3.12, FastAPI |
| Workers | Celery, Redis |
| Agent (Phase 2+) | LangGraph, Google Gemini API |
| Database | PostgreSQL 16 + pgvector, SQLAlchemy, Alembic |
| UI | Next.js, TypeScript, Tailwind |

## Layout

```
backend/         FastAPI app (app/), Celery workers (workers/), migrations, tests
frontend/        Next.js dashboard
sample-repos/    Small projects to push to GitHub and break on purpose
docs/            Project plan
```

## Getting started

### 1. Prerequisites
Docker Desktop, plus (for running things outside Docker) [uv](https://docs.astral.sh/uv/) and Node.js 22+.

### 2. Configure
```bash
cp .env.example .env
```
Fill in at least:
- `GITHUB_TOKEN` — a fine-grained token with **Actions: read** and **Contents: read** on the repos to watch.
  Needed even for public repos: GitHub only serves job logs to authenticated requests.
- `GITHUB_WEBHOOK_SECRET` — any long random string: `python -c "import secrets; print(secrets.token_hex(32))"`
- `GEMINI_API_KEY` — from https://aistudio.google.com/apikey
- `SMEE_URL` — create a channel at https://smee.io/new (forwards GitHub webhooks to your machine)

### 3. Run
```bash
docker compose --profile tunnel up --build
```
- UI: http://localhost:3000 (the System status card should show api, database and redis as `ok`)
- API docs: http://localhost:8000/docs
- Readiness: http://localhost:8000/health/ready

Leave out `--profile tunnel` if you don't need webhooks from GitHub.

### 4. Check Gemini
```bash
cd backend
uv sync
uv run python -m scripts.gemini_smoke
```
It lists the models your key can use and asks the configured fast model a question.
If the default model isn't available to you, change `GEMINI_MODEL_FAST` / `GEMINI_MODEL_SMART` in `.env`.

### 5. Connect a sample repo
1. Create a new GitHub repo and push the contents of `sample-repos/python-calculator` (or `node-todo`) to it.
2. In that repo: **Settings → Webhooks → Add webhook**
   - Payload URL: your `SMEE_URL`
   - Content type: `application/json`
   - Secret: your `GITHUB_WEBHOOK_SECRET`
   - Events: *Let me select individual events* → **Workflow runs**
3. Break the build (see `sample-repos/BREAKAGES.md`) and push.
4. The worker log shows `pipeline.failure_detected` with the repo, run and commit:
   ```bash
   docker compose logs -f worker
   ```

Without a webhook, connected repositories are polled every 5 minutes (`POLL_INTERVAL_SECONDS`).
You can also paste any run URL into **Incidents → Analyse a failed run by URL**.

### 6. What happens next
The failure shows up under **Incidents** within seconds, with the failing step and a highlighted log
excerpt. If `GEMINI_API_KEY` is set, the agent starts automatically (`AUTO_ANALYZE=true`): watch its
steps live on the incident page, then read the diagnosis and the proposed patch.

### 7. Measure the agent (evals)
```bash
cd backend
uv run python -m scripts.run_evals            # 11 real breakages of the sample repos
uv run python -m scripts.run_evals --case impossible_pin
```
It reports classification accuracy, how many patches apply, and token use. It runs against in-memory
copies of the sample repos, so nothing touches GitHub. Expect a few minutes on the free tier.

### API
| Endpoint | Purpose |
|---|---|
| `POST /webhooks/github` | GitHub webhooks (signature verified) |
| `GET/POST /api/repos`, `PATCH /api/repos/{id}` | List, connect, enable/disable repositories |
| `POST /api/analyze-url` | Ingest any run by its GitHub URL |
| `GET /api/incidents`, `GET /api/incidents/{id}` | Incidents with failures, excerpts, analysis, patches |
| `POST /api/incidents/{id}/analyze` | (Re-)run the agent |
| `GET /api/failures/{id}/log` | Full redacted job log |
| `GET /api/stats` | Dashboard numbers |
| `WS /ws/events` | Live updates |

## Development

```bash
# Backend
cd backend
uv run pytest -q          # tests use in-memory SQLite, no Docker needed
uv run ruff check . && uv run ruff format .
uv run mypy app workers scripts evals
uv run alembic revision --autogenerate -m "describe change"   # after editing models

# Frontend
cd frontend
npm run dev
npm run lint && npm run build
```

Optional: `uv run --project backend pre-commit install` to lint on every commit.
