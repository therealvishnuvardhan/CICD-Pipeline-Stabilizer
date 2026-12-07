"""Eval cases: real breakages of the sample repos.

A case is a breaking change (the "commit") to a sample repo in sample-repos/, plus what a good agent
should conclude: an acceptable category and the files a fix should touch.

Most cases have no hand-written log: the eval runner runs the repo's real CI steps in the sandbox to
produce the genuine failing output, then checks whether the agent's patch makes that step pass again
(the Phase 4 exit criterion). A few cases (timeouts, out-of-memory, Docker builds) can't be produced
that way and use a recorded log fixture instead (`log=`, `sandbox=False`).

Run them with `python -m scripts.run_evals` (needs GEMINI_API_KEY and, for sandbox cases, Docker).
"""

import difflib
import os
from dataclasses import dataclass, field
from pathlib import Path

from tests.fixtures.github_logs import CASES

SAMPLE_REPOS = Path(os.environ.get("EVAL_SAMPLE_REPOS") or Path(__file__).resolve().parents[2] / "sample-repos")
LOGS = {c.name: c.log for c in CASES}

PY, NODE = "python-calculator", "node-todo"
WORKFLOW = ".github/workflows/ci.yml"
CORE, INIT, TESTS, REQS = "calculator/core.py", "calculator/__init__.py", "tests/test_core.py", "requirements.txt"
TODO, TODO_TEST, PKG = "src/todo.js", "test/todo.test.js", "package.json"

Mutations = dict[str, tuple[str, str]]


@dataclass
class EvalCase:
    name: str
    repo: str  # folder in sample-repos/
    mutations: Mutations  # path -> (old text, new text); old "" with new text creates the file
    categories: set[str]  # acceptable classifications
    fix_files: set[str] = field(default_factory=set)  # a good patch touches one of these; empty = no patch expected
    log: str | None = None  # recorded fixture (tests/fixtures/github_logs.py); None = produced in the sandbox
    sandbox: bool = True  # counts towards the sandbox fix rate

    def files(self) -> dict[str, str]:
        root = SAMPLE_REPOS / self.repo
        files = {}
        for p in root.rglob("*"):
            rel = p.relative_to(root)
            skip = any(part.endswith("_cache") or part in {"__pycache__", "node_modules"} for part in rel.parts)
            if p.is_file() and not skip:
                try:
                    files[rel.as_posix()] = p.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    continue
        for path, (old, new) in self.mutations.items():
            if old == "" and path not in files:
                files[path] = new
            else:
                assert old in files[path], f"{self.name}: {old!r} not in {path}"
                files[path] = files[path].replace(old, new, 1)
        return files

    def commit_diff(self) -> str:
        root = SAMPLE_REPOS / self.repo
        out: list[str] = []
        after = self.files()
        for path in self.mutations:
            before_path = root / path
            before = before_path.read_text(encoding="utf-8") if before_path.exists() else ""
            out += difflib.unified_diff(
                before.splitlines(keepends=True), after[path].splitlines(keepends=True), f"a/{path}", f"b/{path}"
            )
        return "".join(out)


def py(name: str, mutations: Mutations, categories: set[str], fix: set[str]) -> EvalCase:
    return EvalCase(name, PY, mutations, categories, fix)


def node(name: str, mutations: Mutations, categories: set[str], fix: set[str]) -> EvalCase:
    return EvalCase(name, NODE, mutations, categories, fix)


BUG, LINT, DEP, CONF, TOOL = "code_bug", "lint", "dependency", "pipeline_config", "build_tooling"

EVAL_CASES: list[EvalCase] = [
    # --- python: code bugs ------------------------------------------------------------------------
    py("py_add_subtracts", {CORE: ("return a + b", "return a - b")}, {BUG}, {CORE}),
    py("py_subtract_adds", {CORE: ("return a - b", "return a + b")}, {BUG}, {CORE}),
    py("py_divide_swapped", {CORE: ("return a / b", "return b / a")}, {BUG}, {CORE}),
    py("py_divide_wrong_exception", {CORE: ('raise ZeroDivisionError("cannot', 'raise ValueError("cannot')}, {BUG}, {CORE}),
    py("py_mean_off_by_one", {CORE: ("sum(values) / len(values)", "sum(values) / (len(values) + 1)")}, {BUG}, {CORE}),
    py("py_mean_guard_inverted", {CORE: ("    if not values:", "    if values:")}, {BUG}, {CORE}),
    py("py_mean_returns_sum", {CORE: ("return sum(values) / len(values)", "return sum(values)")}, {BUG}, {CORE}),
    py("py_add_concatenates", {CORE: ("return a + b", "return str(a) + str(b)")}, {BUG}, {CORE}),
    py("py_export_missing", {INIT: ("import add, divide, mean, subtract", "import add, divide, subtract")},
       {BUG, LINT}, {INIT}),
    py("py_function_renamed", {CORE: ("def mean(", "def average(")}, {BUG}, {CORE, INIT}),
    py("py_missing_colon", {CORE: ("def add(a: float, b: float) -> float:", "def add(a: float, b: float) -> float")},
       {BUG, LINT}, {CORE}),
    py("py_bad_indent", {CORE: ("    return a / b", "      return a / b")}, {BUG, LINT}, {CORE}),
    py("py_undefined_name", {CORE: ("return a + b", "return a + c")}, {BUG, LINT}, {CORE}),
    # --- python: wrong tests ----------------------------------------------------------------------
    py("py_test_add_expectation", {TESTS: ("assert add(2, 3) == 5", "assert add(2, 3) == 6")}, {BUG}, {TESTS}),
    py("py_test_subtract_expectation", {TESTS: ("subtract(5, 3) == 2", "subtract(5, 3) == 3")}, {BUG}, {TESTS}),
    py("py_test_mean_expectation", {TESTS: ("== 2.5", "== 2")}, {BUG}, {TESTS}),
    py("py_test_divide_expectation", {TESTS: ("divide(9, 3) == 3", "divide(9, 3) == 4")}, {BUG}, {TESTS}),
    py("py_test_wrong_exception", {TESTS: ("pytest.raises(ZeroDivisionError)", "pytest.raises(ValueError)")},
       {BUG}, {TESTS, CORE}),
    py("py_test_imports_unknown", {TESTS: ("import add, divide, mean, subtract", "import add, divide, mean, power, subtract")},
       {BUG}, {TESTS, CORE, INIT}),
    # --- python: lint -----------------------------------------------------------------------------
    py("py_unused_import", {CORE: ("def add(", "import os\n\n\ndef add(")}, {LINT}, {CORE}),
    py("py_unused_variable", {CORE: ("    if not values:", "    count = len(values)\n    if not values:")}, {LINT}, {CORE}),
    py("py_fstring_without_placeholders", {CORE: ('ValueError("mean of', 'ValueError(f"mean of')}, {LINT}, {CORE}),
    py("py_none_comparison", {CORE: ("    if b == 0:", "    if b == None or b == 0:")}, {LINT}, {CORE}),
    py("py_bare_except", {CORE: ("def mean(", "def safe_add(a, b):\n    try:\n        return a + b\n    except:\n"
                                 "        return 0\n\n\ndef mean(")}, {LINT}, {CORE}),
    py("py_redefined_function", {CORE: ("def subtract(", "def add(a, b):\n    return a + b\n\n\ndef subtract(")},
       {LINT}, {CORE}),
    py("py_lambda_assignment", {CORE: ("def subtract(", "double = lambda x: x * 2\n\n\ndef subtract(")}, {LINT}, {CORE}),
    py("py_star_import", {INIT: ("from calculator.core import", "from calculator.core import *\nfrom calculator.core import")},
       {LINT}, {INIT}),
    # --- python: dependencies ---------------------------------------------------------------------
    py("py_undeclared_requests", {CORE: ("def add(", "import requests\n\n\ndef add(")}, {DEP}, {CORE, REQS}),
    py("py_undeclared_yaml", {CORE: ("def add(", "import yaml\n\n\ndef add(")}, {DEP}, {CORE, REQS}),
    py("py_impossible_pin", {REQS: ("pytest==8.3.4", "pytest==0.0.1")}, {DEP}, {REQS}),
    py("py_package_typo", {REQS: ("pytest==8.3.4", "pytset==8.3.4")}, {DEP}, {REQS}),
    py("py_missing_ruff", {REQS: ("ruff==0.8.4", "")}, {DEP, CONF}, {REQS, WORKFLOW}),
    py("py_missing_pytest", {REQS: ("pytest==8.3.4", "")}, {DEP, CONF}, {REQS, WORKFLOW}),
    py("py_conflicting_pins", {REQS: ("pytest==8.3.4", "pytest==8.3.4\npytest==7.4.0")}, {DEP}, {REQS}),
    # --- python: pipeline config ------------------------------------------------------------------
    py("py_bad_python_version", {WORKFLOW: ('python-version: "3.12"', 'python-version: "3.99"')}, {CONF}, {WORKFLOW}),
    py("py_requirements_path_typo", {WORKFLOW: ("-r requirements.txt", "-r requirement.txt")}, {CONF}, {WORKFLOW}),
    py("py_pytest_command_typo", {WORKFLOW: ("run: pytest -q", "run: pytets -q")}, {CONF}, {WORKFLOW}),
    py("py_wrong_test_dir", {WORKFLOW: ("run: pytest -q", "run: pytest -q test/")}, {CONF}, {WORKFLOW}),
    py("py_ruff_unknown_flag", {WORKFLOW: ("run: ruff check .", "run: ruff check --strict .")}, {CONF}, {WORKFLOW}),
    py("py_pythonpath_wrong", {"pyproject.toml": ('pythonpath = ["."]', 'pythonpath = ["src"]')},
       {CONF, TOOL, BUG}, {"pyproject.toml"}),
    py("py_python_too_old", {WORKFLOW: ('python-version: "3.12"', 'python-version: "3.8"')},
       {CONF, BUG, TOOL, DEP}, {WORKFLOW, CORE}),
    # --- node: code bugs --------------------------------------------------------------------------
    node("node_pending_returns_all", {TODO: ("return this.#items.filter((i) => !i.done);", "return this.#items;")},
         {BUG}, {TODO}),
    node("node_title_not_trimmed", {TODO: ("title: title.trim()", "title")}, {BUG}, {TODO}),
    node("node_id_off_by_one", {TODO: ("id: this.#items.length + 1", "id: this.#items.length")}, {BUG}, {TODO}),
    node("node_complete_sets_false", {TODO: ("item.done = true;", "item.done = false;")}, {BUG}, {TODO}),
    node("node_empty_title_accepted", {TODO: ("if (!title || !title.trim())", "if (!title)")}, {BUG}, {TODO}),
    node("node_error_message_changed", {TODO: ('new Error("title is required")', 'new Error("missing title")')},
         {BUG}, {TODO, TODO_TEST}),
    node("node_syntax_error", {TODO: ("filter((i) => !i.done);", "filter((i) => !i.done;")}, {BUG, LINT}, {TODO}),
    node("node_export_renamed", {TODO: ("export class TodoList", "export class TodoLists")}, {BUG}, {TODO, TODO_TEST}),
    # --- node: wrong tests ------------------------------------------------------------------------
    node("node_test_expectation", {TODO_TEST: ("pending().length, 1)", "pending().length, 2)")}, {BUG}, {TODO_TEST}),
    node("node_test_import_path", {TODO_TEST: ('"../src/todo.js"', '"../src/todos.js"')}, {BUG, TOOL}, {TODO_TEST}),
    node("node_test_assert_module_typo", {TODO_TEST: ('"node:assert/strict"', '"node:asert/strict"')},
         {BUG, DEP}, {TODO_TEST}),
    # --- node: dependencies and config ------------------------------------------------------------
    node("node_missing_package", {TODO: ("export class TodoList", 'import _ from "lodash";\n\nexport class TodoList')},
         {DEP}, {TODO, PKG}),
    node("node_missing_npm_script", {WORKFLOW: ("run: npm test", "run: npm run tests")}, {CONF}, {WORKFLOW, PKG}),
    node("node_bad_node_version", {WORKFLOW: ("node-version: 22", "node-version: 99")}, {CONF}, {WORKFLOW}),
    node("node_test_flag_typo", {PKG: ('"test": "node --test"', '"test": "node --tset"')}, {CONF, TOOL}, {PKG}),
    # --- recorded logs (can't be produced in a sandbox) -----------------------------------------
    EvalCase("job_timeout", PY, {}, {"infra"}, log="job_timeout", sandbox=False),
    EvalCase("node_out_of_memory", NODE, {}, {"infra", TOOL}, log="node_oom", sandbox=False),
    EvalCase(
        "dockerfile_without_lockfile",
        NODE,
        {"Dockerfile": ("", 'FROM node:22-alpine\nWORKDIR /app\nCOPY package.json ./\nRUN npm ci\nCOPY . .\nCMD ["npm", "test"]\n')},
        {TOOL, DEP},
        {"Dockerfile", "package-lock.json"},
        log="docker_build",
        sandbox=False,
    ),
]  # fmt: skip
