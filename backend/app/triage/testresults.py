"""Extract test results from CI logs (pytest, Jest, Vitest, node:test, Go) and JUnit XML reports."""

import re
from dataclasses import dataclass

from defusedxml import ElementTree

_TIMESTAMP = re.compile(r"^\d{4}-\d\d-\d\dT[\d:.]+Z ")
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_DURATION = re.compile(r"\s*\(\d+(\.\d+)?\s*m?s\)$")

PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("pytest", re.compile(r"^(?:FAILED|ERROR) (\S+::\S+)")),
    ("go", re.compile(r"^\s*--- FAIL: (\S+)")),
    ("vitest", re.compile(r"^\s*(?:FAIL|×)\s+(\S+\.(?:test|spec)\.[cm]?[jt]sx?\s+>\s+.+)$")),
    ("jest", re.compile(r"^\s*● (?!Test suite failed to run)(.+?›.+)$")),
    ("node", re.compile(r"^\s*(?:not ok \d+ - |✖ )(.+?)\s*$")),
]
MAX_TESTS = 200


@dataclass(frozen=True)
class TestCaseResult:
    __test__ = False  # not a pytest test class

    name: str
    framework: str
    outcome: str  # failed / passed / skipped


def _clean(line: str) -> str:
    return _ANSI.sub("", _TIMESTAMP.sub("", line)).rstrip()


def parse_failed_tests(log: str) -> list[TestCaseResult]:
    """Names of the tests a job log reports as failed, in order, without duplicates."""
    seen: dict[str, TestCaseResult] = {}
    for raw in log.splitlines():
        line = _clean(raw)
        for framework, pattern in PATTERNS:
            m = pattern.match(line)
            if not m:
                continue
            name = _DURATION.sub("", m.group(1)).strip()
            if framework == "node" and (name.startswith(("failing tests", "/", "#")) or name.endswith(":")):
                continue  # node's summary headings and file paths, not test names
            if name and name not in seen:
                seen[name] = TestCaseResult(name[:500], framework, "failed")
            break
        if len(seen) >= MAX_TESTS:
            break
    return list(seen.values())


def parse_junit(xml: str) -> list[TestCaseResult]:
    """Every test case in a JUnit XML report (any tool's: pytest --junitxml, jest-junit, surefire...)."""
    try:
        root = ElementTree.fromstring(xml)
    except Exception:
        return []
    results = []
    for case in root.iter("testcase"):
        name = case.get("name") or ""
        cls = case.get("classname") or case.get("file") or ""
        full = f"{cls}::{name}" if cls else name
        if case.find("failure") is not None or case.find("error") is not None:
            outcome = "failed"
        elif case.find("skipped") is not None:
            outcome = "skipped"
        else:
            outcome = "passed"
        results.append(TestCaseResult(full[:500], "junit", outcome))
        if len(results) >= 5000:
            break
    return results


QUARANTINE = {
    "pytest": "Mark it `@pytest.mark.flaky(reruns=2)` (pytest-rerunfailures) or "
    '`@pytest.mark.skip(reason="flaky")` while the cause is fixed.',
    "jest": "Add `jest.retryTimes(2)` to the file, or `test.skip(...)` it while the cause is fixed.",
    "vitest": "Use `test(name, { retry: 2 }, fn)`, or `test.skip` while the cause is fixed.",
    "node": "Use `test(name, { skip: 'flaky' }, fn)` while the cause is fixed.",
    "go": 'Call `t.Skip("flaky: see issue")` at the start of the test while the cause is fixed.',
}


def quarantine_hint(framework: str | None) -> str:
    return QUARANTINE.get(framework or "", "Retry or skip it in your test runner and open an issue to fix it.")
