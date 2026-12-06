import pytest

from app.triage import triage_log
from app.triage.clean import clean_log
from app.triage.extract import fingerprint, normalise
from tests.fixtures.github_logs import CASES, Case, Step, build_log


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_triage_finds_failing_step_error_and_category(case: Case) -> None:
    result = triage_log(case.log)
    text = result.excerpt_text()

    assert case.section_contains in (result.section or "")
    assert result.category_hint == case.category
    for needle in case.must_include:
        assert needle in text, f"missing {needle!r} in excerpt:\n{text}"
    for needle in case.must_exclude:
        assert needle not in text, f"noise {needle!r} leaked into excerpt"
    assert any(e and e.highlight for e in result.excerpt)
    assert len([e for e in result.excerpt if e]) < 60  # trimmed, not the whole log


def test_at_least_ten_failure_kinds_are_covered() -> None:
    assert len(CASES) >= 10
    assert len({c.category for c in CASES}) >= 6


def test_clean_strips_timestamps_and_ansi() -> None:
    lines = clean_log("2026-12-05T10:00:00.1234567Z \x1b[31mred\x1b[0m\r\n2026-12-05T10:00:01Z 50%\r100%")
    assert lines == ["red", "100%"]


def test_signature_is_stable_across_runs() -> None:
    case = CASES[0]
    other_day = case.log.replace("2026-12-05T10:", "2027-01-01T23:").replace("in 0.03s", "in 1.71s")
    assert other_day != case.log
    assert triage_log(case.log).signature == triage_log(other_day).signature


def test_different_errors_have_different_signatures() -> None:
    signatures = {triage_log(c.log).signature for c in CASES}
    assert len(signatures) == len(CASES)


def test_normalise_removes_volatile_parts() -> None:
    a = normalise("##[error]Timeout after 3000ms in /tmp/abc123/x.py at 2f9c1d3e")
    b = normalise("Timeout after 5000ms in /tmp/zzz/x.py at 9a8b7c6d")
    assert a == b


def test_fingerprint_depends_on_job() -> None:
    assert fingerprint("o/r", "CI", "test", "sig") != fingerprint("o/r", "CI", "lint", "sig")


def test_excerpt_is_capped() -> None:
    huge = build_log([Step("pytest -q", "\n".join(f"E   AssertionError: case {i}" for i in range(2000)), exit_code=1)])
    result = triage_log(huge, max_lines=100)
    assert len([e for e in result.excerpt if e]) <= 100


def test_secrets_are_redacted_before_extraction() -> None:
    token = "ghp_" + "a1B2c3D4e5" * 4
    log = build_log([Step("deploy", f"Error: auth failed for token {token}", exit_code=1)])
    result = triage_log(log)
    assert token not in result.clean_log
    assert token not in result.excerpt_text()
    assert result.redactions >= 1


def test_empty_log() -> None:
    result = triage_log("")
    assert result.excerpt == [] or all(e is None or e.text == "" for e in result.excerpt)
