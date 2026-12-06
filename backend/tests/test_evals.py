"""Sanity checks for the eval set itself (no LLM): every breakage applies and its log triages as expected."""

import pytest

from app.triage import triage_log
from evals.cases import EVAL_CASES, LOGS, EvalCase


@pytest.mark.parametrize("case", EVAL_CASES, ids=[c.name for c in EVAL_CASES])
def test_case_is_well_formed(case: EvalCase) -> None:
    files = case.files()
    assert ".github/workflows/ci.yml" in files
    for path in case.mutations:
        assert path in files
    if case.mutations:
        assert case.commit_diff().startswith("---")
    assert case.log in LOGS
    assert triage_log(LOGS[case.log]).category_hint.value in case.categories | {"code_bug", "unknown"}


def test_eval_set_covers_patch_and_no_patch_cases() -> None:
    assert sum(1 for c in EVAL_CASES if c.fix_files) >= 8
    assert any(not c.fix_files for c in EVAL_CASES)
