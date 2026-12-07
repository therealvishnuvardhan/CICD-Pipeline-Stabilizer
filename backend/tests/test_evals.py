"""Sanity checks for the eval set itself (no LLM, no Docker): every breakage applies and is well formed.

That each sandbox case really breaks CI is checked with `python -m scripts.run_evals --reproduce-only`
(needs Docker; the Evals workflow runs it).
"""

import pytest

from app.sandbox.workflow import plan_job
from app.triage import triage_log
from evals.cases import EVAL_CASES, LOGS, WORKFLOW, EvalCase


@pytest.mark.parametrize("case", EVAL_CASES, ids=[c.name for c in EVAL_CASES])
def test_case_is_well_formed(case: EvalCase) -> None:
    files = case.files()
    assert WORKFLOW in files
    for path in case.mutations:
        assert path in files
    if case.mutations:
        assert case.commit_diff().startswith("---")
    if case.log is not None:
        assert case.log in LOGS and not case.sandbox
        assert triage_log(LOGS[case.log]).category_hint.value in case.categories | {"code_bug", "unknown"}
    else:  # the sandbox can plan the broken repo's CI job
        encoded = {p: c.encode() for p, c in files.items()}
        assert plan_job(files[WORKFLOW], "test", None, encoded).steps


def test_eval_set_is_big_and_varied() -> None:
    assert len(EVAL_CASES) >= 50
    assert sum(1 for c in EVAL_CASES if c.fix_files and c.sandbox) >= 50
    assert any(not c.fix_files for c in EVAL_CASES)
    assert {c.repo for c in EVAL_CASES} == {"python-calculator", "node-todo"}
    assert len({c.name for c in EVAL_CASES}) == len(EVAL_CASES)
