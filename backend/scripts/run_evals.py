"""Run the agent on the eval cases with the real LLM and report how well it did.

Usage (needs GEMINI_API_KEY; sandbox cases need Docker, e.g. run inside the worker container):
    docker compose exec worker python -m scripts.run_evals                  # all cases
    docker compose exec worker python -m scripts.run_evals --limit 12       # a quick subset
    docker compose exec worker python -m scripts.run_evals --case py_add_subtracts --case node_syntax_error
    docker compose exec worker python -m scripts.run_evals --reproduce-only # check every case breaks CI (no LLM)
    ... --json results.json --report report.md

Each case runs against an in-memory database and an in-memory copy of a sample repo, so nothing touches
GitHub or your real database. The failing log is produced by running the broken repo's CI steps in
the sandbox, and the agent's patch is validated by re-running them with the patch applied.
Free-tier note: about 5-8 LLM calls per case, paced by GEMINI_RPM.
"""

import argparse
import json
import os
import sys
import time
from dataclasses import asdict, dataclass, field

os.environ.setdefault("DATABASE_URL", "sqlite://")  # in-memory DB + in-memory agent checkpointer
os.environ.setdefault("VALIDATION_MODE", "sandbox")

from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.agent.prompts import PROMPT_VERSION  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.models import PatchProposal  # noqa: E402
from app.llm import llm_configured  # noqa: E402
from app.llm.runtime import LangChainRuntime  # noqa: E402
from app.providers.base import RepoRef  # noqa: E402
from app.sandbox.runner import DockerSandbox  # noqa: E402
from app.services.analysis import run_analysis  # noqa: E402
from app.services.ingest import ingest_run  # noqa: E402
from app.tracing import configure_tracing  # noqa: E402
from evals.cases import EVAL_CASES, LOGS, EvalCase  # noqa: E402
from evals.generate import NotReproduced, failing_run  # noqa: E402
from tests.fakes import FakeProvider  # noqa: E402


@dataclass
class Outcome:
    case: str
    category: str | None = None
    category_ok: bool = False
    patch_expected: bool = False
    patch_produced: bool = False
    touches_expected_file: bool = False
    validation: str | None = None  # verified / failed / skipped / error / None (no patch)
    sandbox_case: bool = False
    files_changed: list[str] = field(default_factory=list)
    tokens: int = 0
    seconds: float = 0.0
    error: str | None = None
    error_code: str | None = None
    reproduced: bool = True

    @property
    def fixed(self) -> bool:
        return self.validation == "verified" and self.touches_expected_file

    @property
    def passed(self) -> bool:
        if self.error or not self.reproduced:
            return False
        if not self.patch_expected:
            return self.category_ok and not self.patch_produced
        return self.category_ok and (self.fixed if self.sandbox_case else self.touches_expected_file)


def run_case(case: EvalCase, sandbox: DockerSandbox | None) -> Outcome:
    out = Outcome(case.name, patch_expected=bool(case.fix_files), sandbox_case=case.sandbox and sandbox is not None)
    gh = FakeProvider(files=case.files())
    if case.log is not None or sandbox is None:
        if case.log is None:
            out.error, out.reproduced = "needs Docker to produce its log", False
            return out
        gh.add_failed_run(1, LOGS[case.log], sha="evalsha")
    else:
        try:
            run = failing_run(case, sandbox)
        except NotReproduced as exc:
            out.error, out.reproduced = str(exc), False
            return out
        gh.add_failed_run(1, run.log, job_name=run.job_name, sha="evalsha", step_name=run.step_name)
    gh.commit_diffs["evalsha"] = case.commit_diff()

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    with sessions() as s:
        incident_id = ingest_run(s, gh, RepoRef("github", "eval", case.repo), 1).created[0]
    llm = LangChainRuntime()
    start = time.perf_counter()
    incident = run_analysis(sessions, incident_id, gh, llm)
    out.seconds = round(time.perf_counter() - start, 1)
    with sessions() as s:
        patch = s.scalars(select(PatchProposal).where(PatchProposal.incident_id == incident_id)).first()
    out.category = incident.category
    out.category_ok = incident.category in case.categories
    out.patch_produced = patch is not None
    out.files_changed = patch.files_changed if patch else []
    out.touches_expected_file = (
        bool(set(out.files_changed) & case.fix_files) if case.fix_files else not out.patch_produced
    )
    out.validation = patch.validation_status if patch else None
    out.tokens = llm.tokens_used
    out.error = (incident.analysis or {}).get("error")
    out.error_code = (incident.analysis or {}).get("error_code")
    return out


def reproduce_only(cases: list[EvalCase], sandbox: DockerSandbox) -> int:
    broken = 0
    for case in cases:
        if case.log is not None:
            print(f"  log    {case.name}")
            continue
        try:
            run = failing_run(case, sandbox)
            last = [line for line in run.log.splitlines() if "##[error]" in line or "Error" in line][-1:]
            print(f"  ok     {case.name:34} fails at {run.step_name!r}: {(last[0][29:] if last else '')[:70]}")
        except NotReproduced as exc:
            broken += 1
            print(f"  BROKEN {exc}")
    print(f"\n{len(cases) - broken}/{len(cases)} cases reproduce a CI failure")
    return 1 if broken else 0


def report(results: list[Outcome], model: str) -> str:
    n = len(results)
    usable = [r for r in results if r.reproduced]
    fix_cases = [r for r in usable if r.patch_expected and r.sandbox_case]
    fixed = sum(r.fixed for r in fix_cases)
    rate = fixed / len(fix_cases) if fix_cases else 0.0
    lines = [
        f"## Eval report: prompt {PROMPT_VERSION}, model {model}",
        "",
        "| Metric | Result |",
        "|---|---|",
        f"| Cases passed | {sum(r.passed for r in results)}/{n} |",
        f"| Classification accuracy | {sum(r.category_ok for r in usable)}/{len(usable)} |",
        f"| **Patch makes the failing step pass in the sandbox** | **{fixed}/{len(fix_cases)} ({rate:.0%})**"
        f" {'✅' if rate >= 0.7 else '❌'} target 70% |",
        f"| Patch produced | {sum(r.patch_produced for r in usable if r.patch_expected)}/"
        f"{sum(r.patch_expected for r in usable)} |",
        f"| Tokens | {sum(r.tokens for r in results)} ({sum(r.tokens for r in results) // max(n, 1)} per case) |",
        "",
        "| Case | Result | Category | Validation | Files |",
        "|---|---|---|---|---|",
    ]
    for r in results:
        mark = "✅" if r.passed else ("⚠️" if not r.reproduced else "❌")
        detail = r.error[:80] if r.error else ", ".join(r.files_changed) or "–"
        lines.append(f"| {r.case} | {mark} | {r.category or '–'} | {r.validation or '–'} | {detail} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", action="append", help="run only these cases")
    parser.add_argument("--limit", type=int, help="run the first N cases (spread across categories)")
    parser.add_argument("--reproduce-only", action="store_true", help="only check that each case breaks CI")
    parser.add_argument("--json", help="write results to this file")
    parser.add_argument("--report", help="write a Markdown report to this file")
    args = parser.parse_args()

    get_settings.cache_clear()
    configure_tracing()  # eval runs show up in LangSmith too, when it is configured
    cases = [c for c in EVAL_CASES if not args.case or c.name in args.case]
    if args.limit:
        cases = cases[:: max(1, len(cases) // args.limit)][: args.limit]
    sandbox = DockerSandbox()
    if not sandbox.available():
        print("Docker is not reachable: sandbox cases are skipped. Run inside the worker container.")
        sandbox = None  # type: ignore[assignment]
    if args.reproduce_only:
        if sandbox is None:
            return 1
        return reproduce_only(cases, sandbox)
    if not llm_configured():
        print("GEMINI_API_KEY is not set (in .env or the environment).")
        return 1
    s = get_settings()
    model = (
        s.gemini_model_fast
        if s.gemini_model_fast == s.gemini_model_smart
        else f"{s.gemini_model_fast} / {s.gemini_model_smart}"
    )
    print(f"Running {len(cases)} eval case(s) with {model}, validation: {s.validation_mode}\n")

    results: list[Outcome] = []
    for case in cases:
        try:
            r = run_case(case, sandbox)
        except Exception as exc:  # keep going: one broken case should not hide the rest
            r = Outcome(case.name, patch_expected=bool(case.fix_files), error=f"{type(exc).__name__}: {exc}")
        results.append(r)
        mark = "PASS" if r.passed else ("SKIP" if not r.reproduced else "FAIL")
        print(
            f"{mark}  {r.case:34} category={r.category!s:16} validation={r.validation or '-':9} "
            f"files={','.join(r.files_changed) or '-':32} tokens={r.tokens:>6} {r.seconds:>5}s"
            + (f"\n      error: {r.error}" if r.error else ""),
            flush=True,
        )
        if r.error_code == "llm_quota":
            print(f"\nThe LLM quota is used up: stopping after {len(results)} of {len(cases)} cases.")
            break

    text = report(results, model)
    print("\n" + text)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as f:
            f.write(text)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump([asdict(r) | {"passed": r.passed, "fixed": r.fixed} for r in results], f, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
