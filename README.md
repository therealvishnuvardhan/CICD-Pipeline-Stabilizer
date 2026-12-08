# CI/CD Pipeline Stabilizer

An agentic AI tool that watches CI pipelines, diagnoses failures, proposes a fix patch, and —
after you approve it in the UI — commits it to a branch and opens a pull request.

Full plan: [docs/CICD_Pipeline_Stabilizer_Plan.pdf](docs/CICD_Pipeline_Stabilizer_Plan.pdf)

**Status: Phase 5 done (intelligence & learning).**

| Phase | What works |
|---|---|
| 0 Foundations | Docker stack, signed GitHub webhooks, Redis queue, workers, database |
| 1 Detection & triage | Failed runs are fetched from GitHub (webhook, polling fallback, or "analyse by URL"); logs are cleaned, **secrets redacted**, the failing step and error lines extracted; repeat failures are grouped into one incident; live UI for incidents and repositories |
| 2 Agent | A LangGraph agent on Gemini classifies the failure, reads the repository with tools, writes a minimal patch and checks that it applies (retrying with the error if not). Infra/flaky failures get a recommendation instead of a patch. Eval set + runner |
| 3 Review & PR | The agent pauses for review. Approve (optionally after editing the patch in a side-by-side editor), request changes with feedback, or reject. Approval creates a `stabilizer/fix-…` branch with one commit and opens a labelled PR; its CI result and merge are tracked, and a merge resolves the incident. Optional GitHub sign-in, audit trail, Slack/Discord notifications |
| 4 Validation & reliability | Every patch is re-run before review, in a resource-limited Docker sandbox built from the workflow (or on a temporary branch in real CI); failing output is fed back to the agent for up to 3 attempts. Verdict, run output and a combined confidence score in the UI. Retries for Gemini and GitHub, readable failure reasons, time limits and stuck-run recovery. 59-case eval suite run in CI |
| 5 Intelligence & learning | Outcomes recorded (merged, rejected, passed on re-run) with MTTR. Every analysis is remembered with a pgvector embedding of its error: the agent gets accepted fixes of similar past failures as examples and a `search_similar_incidents` tool, and incident pages show recurring and similar incidents. Flaky tests are found from logs and JUnit artifacts when a failed commit later passes. Metrics dashboard. Per-repository watched branches, ignored workflows, risk policy, auto-analyse and daily LLM budget |
| 6 Next | Security review, GitLab CI, Ollama, CLI, auto-approve policy, full docs |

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
- `GITHUB_TOKEN` — a fine-grained token on the repos to watch, with
  **Actions: read & write** (logs, re-running jobs), **Contents: read & write** (commits on fix branches),
  **Pull requests: read & write** and **Metadata: read**. (If a **Checks: read** option is offered,
  add it so PR status also covers non-Actions CI; without it, GitHub Actions results are used.)
  Needed even for public repos: GitHub only serves job logs to authenticated requests.
  The tool only ever writes to its own `stabilizer/…` branches; it never pushes to your main branch.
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

After pulling changes that add frontend packages (`frontend/package.json`), rebuild with a fresh
`node_modules` volume, or the UI fails with "Module not found":
```bash
docker compose up -d --build --renew-anon-volumes frontend
```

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
   - Events: *Let me select individual events* → **Workflow runs**, **Pull requests**, **Check suites**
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

### 7. Review and open the pull request
On the incident page:
- **Approve & open PR**: commits the patch on top of the failing branch's current head to a new
  `stabilizer/fix-<incident>-v<n>` branch and opens a pull request (labelled `ci-stabilizer`) whose
  description has the root cause, log excerpt and test plan. If someone changed the same files on
  that branch in the meantime, it stops and tells you instead of overwriting their work.
- **Edit before approving**: opens the patch in a side-by-side editor. Your edits go through the same
  safety checks (no secret files, size limits) before they are committed.
- **Request changes**: sends your feedback to the agent, which writes a new version of the patch.
- **Reject**: closes the incident; the reason is kept in the audit log.
- **Re-run failed jobs**: for flaky tests and infrastructure blips.

The PR panel then shows its CI checks and whether it was merged; a merge resolves the incident.

### Patch validation
Before a patch reaches you, the worker checks that it actually fixes the failure (`VALIDATION_MODE`):

- **`sandbox`** (default): downloads the repository at the failing commit, applies the patch and runs
  the failing job's `run:` steps, up to the step that failed, in a throwaway Docker container. The
  image comes from the job's setup actions (`setup-python`, `setup-node`, `setup-java`, `setup-go`),
  its `container:`, or the repository files. Steps that use secrets are skipped; Windows/macOS jobs
  and reusable workflows can't be reproduced and are marked *not validated*.
- **`ci`**: pushes the patch to a temporary `stabilizer/validate-*` branch, waits for your real CI and
  deletes the branch. Slower, but runs exactly what GitHub runs. Those runs never become incidents.
- **`off`**: only checks that the patch applies.

If validation fails, the failing step's output goes back to the agent, which tries again (up to 3
attempts). The incident page shows the verdict (**Verified**, **Still failing**, **Not validated**),
the run output, and a confidence score that combines the model's confidence with the result.

**Sandbox security.** Containers run with all capabilities dropped, `no-new-privileges`, CPU, memory,
process and time limits, and the code is copied in (no host mounts). The worker reaches Docker
through `/var/run/docker.sock`, which is root-equivalent on the host: run the stabilizer on a machine
or VM you're happy to dedicate to it, or use `VALIDATION_MODE=ci` and remove the socket mount.

Failures are recorded with a reason: Gemini quota or outages (retried with backoff first), GitHub
errors and rate limits, timeouts (`ANALYSIS_TIME_LIMIT_SECONDS`) and interrupted workers. An
analysis stuck for longer than the limit is marked failed automatically.

### Sign-in (for a shared server)
By default the UI is open and actions are recorded as `LOCAL_ACTOR`, which is fine on your own machine.
To require GitHub sign-in, create an OAuth app (**GitHub → Settings → Developer settings → OAuth Apps**,
callback URL `http://localhost:8000/auth/callback`) and set `GITHUB_OAUTH_CLIENT_ID`,
`GITHUB_OAUTH_CLIENT_SECRET`, `SESSION_SECRET` and `ALLOWED_GITHUB_USERS`. Then every page and action
needs a signed-in, allowed user.

### Tracing with LangSmith (optional)
To see each agent run step by step (prompts, tool calls, tokens, timings), create a free account at
https://smith.langchain.com, make an API key under **Settings → API Keys**, and set in `.env`:
```
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=lsv2_...
LANGSMITH_PROJECT=ci-stabilizer
```
Restart with `docker compose up -d`. Runs appear in that project, tagged with the incident id and
repository; an analysis and its later review steps share one LangSmith thread. Traces contain the
redacted log excerpts and the code the agent read, so leave tracing off for code you can't share.

### Learning, flaky tests and metrics
- **Memory.** Each analysed incident is stored with an embedding of its error (Gemini
  `gemini-embedding-001` when a key is set, else a local hashing embedder; `EMBEDDING_PROVIDER`).
  When a similar failure arrives, the agent sees up to `MEMORY_EXAMPLES` past fixes that a human
  approved or merged (similarity ≥ `MEMORY_MIN_SIMILARITY`), and can search all past incidents.
  Rejected fixes are never used as examples.
- **Flaky tests.** Failing test names are read from pytest, Jest, Vitest, node:test and Go output, and
  from JUnit XML artifacts (any artifact whose name contains *junit*, *test*, *report* or *results*).
  When the same workflow later passes on the same commit, those tests are recorded as passed too;
  a test with both results on one commit is flaky. Untouched incidents are then closed as
  *passed on re-run*, and the agent is told about known-flaky tests. Green runs arrive by webhook,
  so enable the `workflow_run` event (the polling fallback only sees failures).
- **Metrics** page: failure rate, mean time to recovery, patch acceptance, validation pass rate,
  token use, recurring failures and flaky tests with quarantine suggestions.
- **Repository policy** (the slider icon on a watched repository): watched branches and ignored
  workflows (globs), the riskiest patch that may become a PR, automatic analysis on/off, and a daily
  LLM token budget.

### 8. Measure the agent (evals)
59 real breakages of the two sample repos: code bugs, wrong tests, lint, dependencies and pipeline
config. For each one the sandbox runs the broken repo's CI to produce the genuine failing log; the
agent analyses it and its patch is validated by running CI again. Run inside the worker (it has
Docker and the sample repos):
```bash
docker compose exec worker python -m scripts.run_evals --reproduce-only   # every case breaks CI (no LLM)
docker compose exec worker python -m scripts.run_evals --limit 12         # quick subset
docker compose exec worker python -m scripts.run_evals --report report.md       # lands in backend/
docker compose exec worker python -m scripts.run_evals --case py_mean_off_by_one
```
The report gives classification accuracy and the share of patches that make the failing step pass
in the sandbox (target: 70%). Nothing touches GitHub or your database. The free tier allows only a
limited number of requests a day (as few as 20 per model on some keys: about 3 cases),
so run subsets, spread a full run over several days, or use a paid key. A run stops when the quota is gone. The **Evals** workflow runs the
suite on pull requests that change the agent, prompts or sandbox (add a `GEMINI_API_KEY` secret).

### API
| Endpoint | Purpose |
|---|---|
| `POST /webhooks/github` | GitHub webhooks (signature verified) |
| `GET/POST /api/repos`, `PATCH /api/repos/{id}` | List, connect, enable/disable repositories |
| `POST /api/analyze-url` | Ingest any run by its GitHub URL |
| `GET /api/incidents`, `GET /api/incidents/{id}` | Incidents with failures, excerpts, analysis, patches |
| `POST /api/incidents/{id}/analyze` | (Re-)run the agent |
| `POST /api/incidents/{id}/review` | Approve (opens the PR, optional edited files), reject, or regenerate with feedback |
| `POST /api/incidents/{id}/rerun`, `/resolve` | Re-run the failed jobs on GitHub; close the incident by hand |
| `GET /api/audit` | Who did what, and when |
| `GET /api/settings` | Current configuration (never secret values) |
| `GET /auth/me`, `/auth/login`, `POST /auth/logout` | Optional GitHub sign-in |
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
