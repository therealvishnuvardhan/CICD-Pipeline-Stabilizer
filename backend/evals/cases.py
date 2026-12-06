"""Eval cases: real breakages of the sample repos, paired with the CI log they produce.

Each case starts from a sample repo in sample-repos/, applies a breaking change (the "commit"),
and records what a good agent should conclude: an acceptable category and the files a fix should
touch. Run them with `uv run python -m scripts.run_evals` (needs GEMINI_API_KEY).
"""

import difflib
from dataclasses import dataclass, field
from pathlib import Path

from tests.fixtures.github_logs import CASES

SAMPLE_REPOS = Path(__file__).resolve().parents[2] / "sample-repos"
LOGS = {c.name: c.log for c in CASES}


@dataclass
class EvalCase:
    name: str
    repo: str  # folder in sample-repos/
    log: str  # fixture name in tests/fixtures/github_logs.py
    mutations: dict[str, tuple[str, str]]  # path -> (old text, new text); old "" with new text creates the file
    categories: set[str]  # acceptable classifications
    fix_files: set[str] = field(default_factory=set)  # a good patch touches at least one; empty = no patch expected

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


PY, NODE = "python-calculator", "node-todo"
WORKFLOW = ".github/workflows/ci.yml"

EVAL_CASES: list[EvalCase] = [
    EvalCase("wrong_test_expectation", PY, "pytest_assertion",
             {"tests/test_core.py": ("assert add(2, 3) == 5", "assert add(2, 3) == 6")},
             {"code_bug"}, {"tests/test_core.py"}),
    EvalCase("undeclared_dependency", PY, "pytest_import_error",
             {"calculator/core.py": ("def add(", "import requests\n\n\ndef add(")},
             {"dependency"}, {"calculator/core.py", "requirements.txt"}),
    EvalCase("unused_import_lint", PY, "ruff_lint",
             {"calculator/core.py": ("def add(", "import os\n\n\ndef add(")},
             {"lint"}, {"calculator/core.py"}),
    EvalCase("bad_python_version", PY, "setup_python_bad_version",
             {WORKFLOW: ('python-version: "3.12"', 'python-version: "3.99"')},
             {"pipeline_config"}, {WORKFLOW}),
    EvalCase("impossible_pin", PY, "pip_no_matching_distribution",
             {"requirements.txt": ("pytest==8.3.4", "pytest==0.0.1")},
             {"dependency"}, {"requirements.txt"}),
    EvalCase("pending_returns_everything", NODE, "node_test_failure",
             {"src/todo.js": ("return this.#items.filter((i) => !i.done);", "return this.#items;")},
             {"code_bug"}, {"src/todo.js"}),
    EvalCase("missing_npm_script", NODE, "npm_missing_script",
             {WORKFLOW: ("run: npm test", "run: npm run tests")},
             {"pipeline_config"}, {WORKFLOW, "package.json"}),
    EvalCase("missing_node_package", NODE, "node_module_not_found",
             {"src/todo.js": ("export class TodoList", 'import _ from "lodash";\n\nexport class TodoList')},
             {"dependency"}, {"src/todo.js", "package.json"}),
    EvalCase("job_timeout", PY, "job_timeout", {}, {"infra"}),
    EvalCase("node_out_of_memory", NODE, "node_oom", {}, {"infra", "build_tooling"}),
    EvalCase("dockerfile_without_lockfile", NODE, "docker_build",
             {"Dockerfile": ("", "FROM node:22-alpine\nWORKDIR /app\nCOPY package.json ./\nRUN npm ci\nCOPY . .\n"
                                 'CMD ["npm", "test"]\n')},
             {"build_tooling", "dependency"}, {"Dockerfile", "package-lock.json"}),
]  # fmt: skip
