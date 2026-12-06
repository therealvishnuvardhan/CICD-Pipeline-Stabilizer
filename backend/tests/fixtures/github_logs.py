"""Realistic GitHub Actions job logs for triage tests.

`build_log` produces the same shape GitHub serves from /actions/jobs/{id}/logs: timestamped
lines, ANSI colours, `##[group]Run ...` step headers and a `##[error]` marker on the failed step.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from app.db.models import FailureCategory as C


@dataclass
class Step:
    command: str
    output: str
    exit_code: int = 0
    error_annotation: str | None = None  # extra ##[error] line some actions print


def build_log(steps: list[Step], start: datetime | None = None) -> str:
    t = start or datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    out: list[str] = []

    def emit(line: str) -> None:
        nonlocal t
        t += timedelta(milliseconds=137)
        out.append(t.strftime("%Y-%m-%dT%H:%M:%S.%f") + "0Z " + line)

    for line in [
        "Current runner version: '2.321.0'",
        "Operating System",
        "  Ubuntu",
        "  24.04.1",
        "Runner Image",
        "  Image: ubuntu-24.04",
        "GITHUB_TOKEN Permissions",
        "  Contents: read",
        "Secret source: Actions",
        "Prepare workflow directory",
        "Prepare all required actions",
        "Getting action download info",
        "Download action repository 'actions/checkout@v4' (SHA:11bd71901bbe5b1630ceea73d27597364c9af683)",
        "Complete job name: test",
    ]:
        emit(line)
    for step in steps:
        emit(f"##[group]Run {step.command.splitlines()[0]}")
        emit(f"\x1b[36;1m{step.command}\x1b[0m")
        emit("shell: /usr/bin/bash -e {0}")
        emit("env:")
        emit("  pythonLocation: /opt/hostedtoolcache/Python/3.12.7/x64")
        emit("##[endgroup]")
        for line in step.output.strip("\n").splitlines():
            emit(line)
        if step.error_annotation:
            emit(f"##[error]{step.error_annotation}")
        if step.exit_code:
            emit(f"##[error]Process completed with exit code {step.exit_code}.")
            break
    emit("Post job cleanup.")
    emit("[command]/usr/bin/git version")
    emit("git version 2.47.1")
    emit("Cleaning up orphan processes")
    return "\n".join(out) + "\n"


CHECKOUT = Step("actions/checkout@v4", "Syncing repository: octo/python-calculator\nGetting Git version info")
SETUP_PY = Step("actions/setup-python@v5", "Installed versions\n  Successfully set up CPython (3.12.7)")
PIP_OK = Step(
    "pip install -r requirements.txt", "Collecting pytest==8.3.4\nSuccessfully installed pytest-8.3.4 ruff-0.8.4"
)
SETUP_NODE = Step("actions/setup-node@v4", "Found in cache @ /opt/hostedtoolcache/node/22.11.0/x64")


@dataclass
class Case:
    name: str
    log: str
    category: C
    section_contains: str
    must_include: list[str]  # substrings that must appear in the excerpt
    must_exclude: list[str] = field(default_factory=lambda: ["Current runner version", "git version 2.47.1"])


CASES: list[Case] = [
    Case(
        "pytest_assertion",
        build_log(
            [
                CHECKOUT,
                SETUP_PY,
                PIP_OK,
                Step(
                    "pytest -q",
                    """
..F..                                                                    [100%]
=================================== FAILURES ===================================
___________________________________ test_add ___________________________________

    def test_add():
>       assert add(2, 3) == 6
E       assert 5 == 6
E        +  where 5 = add(2, 3)

tests/test_core.py:7: AssertionError
=========================== short test summary info ============================
FAILED tests/test_core.py::test_add - assert 5 == 6
1 failed, 4 passed in 0.03s
""",
                    exit_code=1,
                ),
            ]
        ),
        C.CODE_BUG,
        "pytest",
        ["FAILED tests/test_core.py::test_add - assert 5 == 6", "E       assert 5 == 6", "Run pytest -q"],
    ),
    Case(
        "pytest_import_error",
        build_log(
            [
                CHECKOUT,
                SETUP_PY,
                PIP_OK,
                Step(
                    "pytest -q",
                    """
==================================== ERRORS ====================================
_____________________ ERROR collecting tests/test_core.py ______________________
ImportError while importing test module '/home/runner/work/calc/calc/tests/test_core.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/hostedtoolcache/Python/3.12.7/x64/lib/python3.12/importlib/__init__.py:90: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
tests/test_core.py:3: in <module>
    from calculator import add, divide, mean, subtract
calculator/core.py:1: in <module>
    import requests
E   ModuleNotFoundError: No module named 'requests'
=========================== short test summary info ============================
ERROR tests/test_core.py
!!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 0.08s
""",
                    exit_code=2,
                ),
            ]
        ),
        C.DEPENDENCY,
        "pytest",
        ["ModuleNotFoundError: No module named 'requests'", "import requests"],
    ),
    Case(
        "ruff_lint",
        build_log(
            [
                CHECKOUT,
                SETUP_PY,
                PIP_OK,
                Step(
                    "ruff check .",
                    """
calculator/core.py:1:8: F401 [*] `os` imported but unused
Found 1 error.
[*] 1 fixable with the `--fix` option.
""",
                    exit_code=1,
                ),
            ]
        ),
        C.LINT,
        "ruff",
        ["calculator/core.py:1:8: F401 [*] `os` imported but unused"],
    ),
    Case(
        "setup_python_bad_version",
        build_log(
            [
                CHECKOUT,
                Step(
                    "actions/setup-python@v5",
                    """
Installed versions
  Version 3.99 was not found in the local cache
""",
                    error_annotation="The version '3.99' with architecture 'x64' was not found for Ubuntu 24.04.",
                ),
            ]
        ),
        C.PIPELINE_CONFIG,
        "setup-python",
        ["The version '3.99' with architecture 'x64' was not found"],
    ),
    Case(
        "pip_no_matching_distribution",
        build_log(
            [
                CHECKOUT,
                SETUP_PY,
                Step(
                    "pip install -r requirements.txt",
                    """
ERROR: Could not find a version that satisfies the requirement pytest==0.0.1 (from versions: 2.0.0, 8.3.4)
ERROR: No matching distribution found for pytest==0.0.1
""",
                    exit_code=1,
                ),
            ]
        ),
        C.DEPENDENCY,
        "pip install",
        ["No matching distribution found for pytest==0.0.1"],
    ),
    Case(
        "node_test_failure",
        build_log(
            [
                CHECKOUT,
                SETUP_NODE,
                Step(
                    "npm test",
                    """
> node-todo@1.0.0 test
> node --test

✔ adds a todo (0.9ms)
✔ rejects empty titles (0.3ms)
✖ completes a todo (1.2ms)
  AssertionError [ERR_ASSERTION]: Expected values to be strictly equal:

  2 !== 1

      at TestContext.<anonymous> (file:///home/runner/work/node-todo/node-todo/test/todo.test.js:18:10)
ℹ tests 3
ℹ pass 2
ℹ fail 1
""",
                    exit_code=1,
                ),
            ]
        ),
        C.CODE_BUG,
        "npm test",
        ["✖ completes a todo", "2 !== 1"],
    ),
    Case(
        "npm_missing_script",
        build_log(
            [
                CHECKOUT,
                SETUP_NODE,
                Step(
                    "npm run tests",
                    """
npm error Missing script: "tests"
npm error
npm error Did you mean this?
npm error   npm test # Test a package
npm error A complete log of this run can be found in: /home/runner/.npm/_logs/2026-12-05T10_00_01_000Z-debug-0.log
""",
                    exit_code=1,
                ),
            ]
        ),
        C.PIPELINE_CONFIG,
        "npm run tests",
        ['npm error Missing script: "tests"'],
    ),
    Case(
        "node_module_not_found",
        build_log(
            [
                CHECKOUT,
                SETUP_NODE,
                Step(
                    "npm test",
                    """
> node --test

node:internal/modules/esm/resolve:839
  throw new ERR_MODULE_NOT_FOUND(packageName, fileURLToPath(base), null);
        ^
Error [ERR_MODULE_NOT_FOUND]: Cannot find package 'lodash' imported from /home/runner/work/node-todo/node-todo/src/todo.js
✖ test/todo.test.js (45.1ms)
ℹ fail 1
""",
                    exit_code=1,
                ),
            ]
        ),
        C.DEPENDENCY,
        "npm test",
        ["Cannot find package 'lodash'"],
    ),
    Case(
        "job_timeout",
        build_log(
            [
                CHECKOUT,
                SETUP_PY,
                Step(
                    "pytest -q",
                    """
....
""",
                    error_annotation="The job running on runner GitHub Actions 12 has exceeded the maximum execution time of 10 minutes.",
                ),
            ]
        ),
        C.INFRA,
        "pytest",
        ["has exceeded the maximum execution time"],
    ),
    Case(
        "node_oom",
        build_log(
            [
                CHECKOUT,
                SETUP_NODE,
                Step(
                    "npm run build",
                    """
> next build
<--- Last few GCs --->
FATAL ERROR: Reached heap limit Allocation failed - JavaScript heap out of memory
""",
                    exit_code=134,
                ),
            ]
        ),
        C.INFRA,
        "npm run build",
        ["JavaScript heap out of memory"],
    ),
    Case(
        "docker_build",
        build_log(
            [
                CHECKOUT,
                Step(
                    "docker build -t app .",
                    """
#7 [3/5] RUN npm ci
#7 0.512 npm error code EUSAGE
#7 0.513 npm error The `npm ci` command can only install with an existing package-lock.json
#7 ERROR: process "/bin/sh -c npm ci" did not complete successfully: exit code: 1
------
 > [3/5] RUN npm ci:
------
ERROR: failed to solve: process "/bin/sh -c npm ci" did not complete successfully: exit code: 1
""",
                    exit_code=1,
                ),
            ]
        ),
        C.BUILD_TOOLING,
        "docker build",
        ["ERROR: failed to solve", "npm ci` command can only install"],
    ),
    Case(
        "typescript_error",
        build_log(
            [
                CHECKOUT,
                SETUP_NODE,
                Step(
                    "npx tsc --noEmit",
                    """
src/todo.ts(12,5): error TS2322: Type 'string' is not assignable to type 'number'.
""",
                    exit_code=2,
                ),
            ]
        ),
        C.CODE_BUG,
        "tsc",
        ["error TS2322"],
    ),
]
