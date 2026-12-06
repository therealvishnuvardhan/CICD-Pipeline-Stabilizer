"""Run the agent on the eval cases with the real LLM and report how well it did.

Usage (from backend/, needs GEMINI_API_KEY):
    uv run python -m scripts.run_evals                 # all cases
    uv run python -m scripts.run_evals --case impossible_pin
    uv run python -m scripts.run_evals --json results.json

Each case uses an in-memory database and an in-memory copy of a sample repo, so nothing touches
GitHub or your real database. Free-tier note: about 4-6 LLM calls per case, paced by GEMINI_RPM.
"""

import argparse
import json
import os
import sys
import time
from dataclasses import asdict, dataclass

os.environ.setdefault("DATABASE_URL", "sqlite://")  # in-memory DB + in-memory agent checkpointer

from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.models import PatchProposal  # noqa: E402
from app.llm import llm_configured  # noqa: E402
from app.llm.runtime import LangChainRuntime  # noqa: E402
from app.providers.base import RepoRef  # noqa: E402
from app.services.analysis import run_analysis  # noqa: E402
from app.services.ingest import ingest_run  # noqa: E402
from app.tracing import configure_tracing  # noqa: E402
from evals.cases import EVAL_CASES, LOGS, EvalCase  # noqa: E402
from tests.fakes import FakeProvider  # noqa: E402


@dataclass
class Outcome:
    case: str
    category: str | None
    category_ok: bool
    patch_expected: bool
    patch_applies: bool
    touches_expected_file: bool
    files_changed: list[str]
    tokens: int
    seconds: float
    error: str | None = None


def run_case(case: EvalCase) -> Outcome:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    gh = FakeProvider(files=case.files())
    gh.add_failed_run(1, LOGS[case.log], sha="evalsha")
    gh.commit_diffs["evalsha"] = case.commit_diff()

    with sessions() as s:
        incident_id = ingest_run(s, gh, RepoRef("github", "eval", case.repo), 1).created[0]
    llm = LangChainRuntime()
    start = time.perf_counter()
    incident = run_analysis(sessions, incident_id, gh, llm)
    elapsed = time.perf_counter() - start
    with sessions() as s:
        patch = s.scalars(select(PatchProposal).where(PatchProposal.incident_id == incident_id)).first()
    files = patch.files_changed if patch else []
    return Outcome(
        case=case.name,
        category=incident.category,
        category_ok=incident.category in case.categories,
        patch_expected=bool(case.fix_files),
        patch_applies=patch is not None,
        touches_expected_file=bool(set(files) & case.fix_files) if case.fix_files else patch is None,
        files_changed=files,
        tokens=llm.tokens_used,
        seconds=round(elapsed, 1),
        error=(incident.analysis or {}).get("error"),
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", action="append", help="run only these cases")
    parser.add_argument("--json", help="write results to this file")
    args = parser.parse_args()

    get_settings.cache_clear()
    configure_tracing()  # eval runs show up in LangSmith too, when it is configured
    if not llm_configured():
        print("GEMINI_API_KEY is not set (in .env or the environment).")
        return 1
    cases = [c for c in EVAL_CASES if not args.case or c.name in args.case]
    s = get_settings()
    print(f"Running {len(cases)} eval case(s) with {s.gemini_model_fast} / {s.gemini_model_smart}\n")

    results: list[Outcome] = []
    for case in cases:
        try:
            r = run_case(case)
        except Exception as exc:  # keep going: one broken case should not hide the rest
            r = Outcome(case.name, None, False, bool(case.fix_files), False, False, [], 0, 0, str(exc))
        results.append(r)
        mark = "PASS" if r.category_ok and r.touches_expected_file and not r.error else "FAIL"
        print(
            f"{mark}  {r.case:30} category={r.category!s:16} patch={'yes' if r.patch_applies else 'no ':3} "
            f"files={','.join(r.files_changed) or '-':40} tokens={r.tokens:>6} {r.seconds:>5}s"
            + (f"\n      error: {r.error}" if r.error else "")
        )

    n = len(results)
    with_patch = [r for r in results if r.patch_expected]
    print(f"\nClassification accuracy: {sum(r.category_ok for r in results)}/{n}")
    if with_patch:
        print(f"Patch produced and applies: {sum(r.patch_applies for r in with_patch)}/{len(with_patch)}")
        print(f"Patch touches an expected file: {sum(r.touches_expected_file for r in with_patch)}/{len(with_patch)}")
    print(f"Tokens: {sum(r.tokens for r in results)} total, {sum(r.tokens for r in results) // max(n, 1)} per case")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump([asdict(r) for r in results], f, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
