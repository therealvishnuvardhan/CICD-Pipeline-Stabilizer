"""Error patterns for common CI tools.

Each pattern marks a line as an error line and carries a category *hint*. The hint is only a
heuristic used before the LLM classifies the failure (Phase 2); the highest-priority match wins.
"""

import re
from dataclasses import dataclass

from app.db.models import FailureCategory as C


@dataclass(frozen=True)
class ErrorPattern:
    name: str
    regex: re.Pattern[str]
    category: C
    priority: int  # higher wins when choosing the primary error
    before: int = 2  # context lines to keep before a match
    after: int = 6  # ... and after


def _p(name: str, pattern: str, category: C, priority: int, before: int = 2, after: int = 6) -> ErrorPattern:
    return ErrorPattern(name, re.compile(pattern), category, priority, before, after)


PATTERNS: list[ErrorPattern] = [
    # --- infrastructure / transient ------------------------------------------------------
    _p(
        "job_timeout", r"has exceeded the maximum execution time|The job was canceled because .* timed out", C.INFRA, 95
    ),
    _p("oom", r"JavaScript heap out of memory|exit code 137|Out of memory|MemoryError\b|\bKilled\s*$", C.INFRA, 94),
    _p("disk_full", r"No space left on device", C.INFRA, 93),
    _p(
        "network",
        r"ECONNRESET|ETIMEDOUT|EAI_AGAIN|Connection reset by peer|Temporary failure in name resolution"
        r"|429 Too Many Requests|toomanyrequests|Could not resolve host|502 Bad Gateway|503 Service Unavailable",
        C.INFRA,
        92,
    ),
    _p("runner_lost", r"The runner has received a shutdown signal|lost communication with the server", C.INFRA, 91),
    # --- pipeline configuration ------------------------------------------------------------
    _p(
        "invalid_workflow", r"Invalid workflow file|The workflow is not valid|Unexpected value '", C.PIPELINE_CONFIG, 90
    ),
    _p("unresolvable_action", r"Unable to resolve action|Can't find 'action\.yml'", C.PIPELINE_CONFIG, 89),
    _p(
        "toolchain_version",
        r"Version .+ with arch .+ not found|Unable to find Node version|Could not find a version that satisfies .*python"
        r"|The version '.+' with architecture '.+' was not found",
        C.PIPELINE_CONFIG,
        88,
        after=4,
    ),
    _p("missing_script", r"npm (?:ERR!|error) Missing script|error Command \".+\" not found", C.PIPELINE_CONFIG, 87),
    _p(
        "command_not_found",
        r"command not found|is not recognized as an internal or external command",
        C.PIPELINE_CONFIG,
        86,
    ),
    _p(
        "missing_secret",
        r"Input required and not supplied|secret .* is not set|Context access might be invalid",
        C.PIPELINE_CONFIG,
        85,
    ),
    _p("no_such_file", r"can't open file .*No such file|ENOENT: no such file or directory", C.PIPELINE_CONFIG, 60),
    # --- dependencies -------------------------------------------------------------------
    _p(
        "py_module_not_found",
        r"ModuleNotFoundError: No module named|ImportError: cannot import name",
        C.DEPENDENCY,
        80,
        before=6,
    ),
    _p(
        "pip_resolution",
        r"No matching distribution found|Could not find a version that satisfies the requirement|ResolutionImpossible"
        r"|Cannot install .* because these package versions have conflicting dependencies",
        C.DEPENDENCY,
        80,
    ),
    _p(
        "node_module_not_found",
        r"ERR_MODULE_NOT_FOUND|Cannot find module|Cannot find package",
        C.DEPENDENCY,
        80,
        after=4,
    ),
    _p(
        "npm_resolution",
        r"npm (?:ERR!|error) code (?:ERESOLVE|E404|ETARGET)|No matching version found for",
        C.DEPENDENCY,
        80,
    ),
    _p(
        "lockfile",
        r"lockfile.*(?:out of date|needs to be updated)|npm ci.* can only install packages when your package"
        r"|`npm ci` can only install",
        C.DEPENDENCY,
        79,
    ),
    _p("maven_dependency", r"Could not resolve dependencies for project|Could not find artifact", C.DEPENDENCY, 78),
    # --- build tooling ----------------------------------------------------------------------
    _p(
        "docker_build",
        r"ERROR: failed to solve|failed to compute cache key|ERROR \[.*\] RUN ",
        C.BUILD_TOOLING,
        70,
        before=8,
    ),
    _p("gradle_build", r"FAILURE: Build failed with an exception|> Task .+ FAILED", C.BUILD_TOOLING, 55),
    _p("maven_build", r"BUILD FAILURE|\[ERROR\] Failed to execute goal", C.BUILD_TOOLING, 54),
    # --- lint / format / types --------------------------------------------------------------
    _p("ruff", r"^[\w./-]+\.py:\d+:\d+: [A-Z]+\d+ |^Found \d+ errors?\.|Would reformat:", C.LINT, 65),
    _p("flake8", r"^[\w./-]+\.py:\d+:\d+: [EFWC]\d{3} ", C.LINT, 65),
    _p("eslint", r"^\s+\d+:\d+\s+error\s+|✖ \d+ problems?", C.LINT, 65),
    _p("prettier", r"Code style issues found|\[warn\] .*Forgot to run Prettier", C.LINT, 64),
    _p("black", r"would reformat |Oh no! .* would be reformatted", C.LINT, 64),
    _p("mypy", r"^[\w./-]+\.py:\d+: error: .*\[[\w-]+\]$|^Found \d+ errors? in \d+ files?", C.LINT, 63),
    _p("tsc", r"error TS\d+:", C.CODE_BUG, 62),
    # --- tests and code ---------------------------------------------------------------------
    _p("pytest_failed", r"^FAILED [\w./-]+::|^ERROR [\w./-]+(?:::\S+)? - ", C.CODE_BUG, 50, before=0, after=0),
    _p("pytest_collect", r"^ERROR collecting |Interrupted: \d+ errors? during collection", C.CODE_BUG, 49),
    _p("pytest_assert", r"^E\s{2,}\S", C.CODE_BUG, 48, before=4, after=4),
    _p("py_traceback", r"^Traceback \(most recent call last\)", C.CODE_BUG, 47, before=0, after=12),
    _p("py_error", r"^\w*(?:Error|Exception): ", C.CODE_BUG, 46, before=6, after=2),
    _p("node_test_fail", r"^not ok \d+ |^✖ .+\(\d|^ℹ fail [1-9]|^# fail [1-9]", C.CODE_BUG, 45, after=12),
    _p("jest_fail", r"^\s*● |^Tests:\s+.*\d+ failed", C.CODE_BUG, 45, after=10),
    _p("go_test", r"^--- FAIL: |^FAIL\s+\S+", C.CODE_BUG, 45, after=8),
    _p("junit_fail", r"Tests run: \d+, Failures: [1-9]|Tests run: \d+, Failures: \d+, Errors: [1-9]", C.CODE_BUG, 44),
    _p("compile_error", r"error\[E\d+\]|: error: |SyntaxError: ", C.CODE_BUG, 43),
    # --- generic --------------------------------------------------------------------------------
    _p("generic_error", r"(?i)^(?:error|fatal|npm err!|npm error)[:!\s]", C.UNKNOWN, 10),
]

# GitHub's own annotation of the failed command. Marks where the failing step ended.
GH_ERROR_RE = re.compile(r"^##\[error\]")
GH_EXIT_CODE_RE = re.compile(r"^##\[error\]Process completed with exit code \d+\.?$")


def match_line(line: str) -> ErrorPattern | None:
    """Return the highest-priority pattern matching this line, if any."""
    best: ErrorPattern | None = None
    for p in PATTERNS:
        if (best is None or p.priority > best.priority) and p.regex.search(line):
            best = p
    return best
