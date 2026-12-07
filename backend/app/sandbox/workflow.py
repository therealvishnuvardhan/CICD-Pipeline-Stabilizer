"""Turn a GitHub Actions job into a plan the sandbox can run.

The sandbox does not emulate GitHub Actions. It approximates the failing job well enough to answer
"does this step pass now?": it picks a container image from the job's setup actions (or the files in
the repository), then runs the job's `run:` steps in order, up to and including the step that failed.
`uses:` steps other than the known setup actions are skipped (checkout is implicit: the repository is
already in /workspace).
"""

import re
from dataclasses import dataclass, field
from typing import Any

import yaml

DEFAULT_PYTHON = "3.12"
DEFAULT_NODE = "22"
DEFAULT_JAVA = "21"
DEFAULT_GO = "1.23"
FALLBACK_IMAGE = "buildpack-deps:bookworm"  # git, curl, compilers; no language runtime in particular

EXPRESSION = re.compile(r"\$\{\{\s*(.*?)\s*\}\}")


class PlanError(Exception):
    """The job cannot be reproduced in the sandbox (e.g. a Windows runner); validation is skipped."""


@dataclass
class StepPlan:
    name: str
    run: str
    env: dict[str, str] = field(default_factory=dict)
    workdir: str | None = None
    shell: str = "bash"
    continue_on_error: bool = False


@dataclass
class JobPlan:
    job: str
    image: str
    ecosystem: str
    steps: list[StepPlan]
    env: dict[str, str] = field(default_factory=dict)
    setup_step: str | None = None  # the setup action that chose the image (its failure = image missing)
    notes: list[str] = field(default_factory=list)


def _norm(name: str | None) -> str:
    return re.sub(r"\s+", " ", (name or "").strip()).lower()


def _matrix_values(job: dict[str, Any], job_name: str) -> dict[str, str]:
    """Values for ${{ matrix.* }}: taken from the job name's "(a, b)" suffix if present, else the first entry."""
    matrix = (job.get("strategy") or {}).get("matrix") or {}
    if not isinstance(matrix, dict):
        return {}
    keys = [k for k in matrix if k not in {"include", "exclude"}]
    values: dict[str, str] = {}
    for k in keys:
        v = matrix[k]
        if isinstance(v, list) and v:
            values[k] = str(v[0])
        elif not isinstance(v, list | dict):
            values[k] = str(v)
    suffix = re.search(r"\(([^)]*)\)\s*$", job_name)
    if suffix:
        parts = [p.strip() for p in suffix.group(1).split(",")]
        scalar_keys = [k for k in keys if isinstance(matrix[k], list)]
        for k, part in zip(scalar_keys, parts, strict=False):
            values[k] = part
    for extra in matrix.get("include") or []:
        if isinstance(extra, dict):
            for k, v in extra.items():
                values.setdefault(k, str(v))
    return values


class _Resolver:
    def __init__(self, matrix: dict[str, str], env: dict[str, str], sha: str | None):
        self.matrix, self.env, self.sha = matrix, env, sha
        self.unresolved: set[str] = set()

    def __call__(self, text: str) -> str:
        def sub(m: re.Match[str]) -> str:
            expr = m.group(1)
            if expr.startswith("matrix.") and expr[7:] in self.matrix:
                return self.matrix[expr[7:]]
            if expr.startswith("env.") and expr[4:] in self.env:
                return self.env[expr[4:]]
            if expr == "github.workspace":
                return "/workspace"
            if expr == "github.sha" and self.sha:
                return self.sha
            if expr in {"runner.os"}:
                return "Linux"
            self.unresolved.add(expr)
            return ""

        return EXPRESSION.sub(sub, text)


def _literal_env(raw: Any, resolve: _Resolver) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    out = {}
    for k, v in raw.items():
        value = resolve(str(v))
        if "secrets." in str(v):
            continue  # secrets are never available in the sandbox
        out[str(k)] = value
    return out


def _version(value: Any, default: str) -> str:
    v = str(value or "").strip().strip("'\"")
    if not v or v in {"latest", "stable", "lts/*", "node", "*"}:
        return default
    v = v.removesuffix(".x").removesuffix(".*")
    return v


def _read_version_file(files: dict[str, bytes], path: Any) -> str | None:
    if not path:
        return None
    data = files.get(str(path).lstrip("./"))
    return data.decode(errors="replace").strip().splitlines()[0].strip().lstrip("v") if data else None


def _image_from_setup(step: dict[str, Any], resolve: _Resolver, files: dict[str, bytes]) -> tuple[str, str] | None:
    uses = str(step.get("uses") or "")
    w = {k: resolve(str(v)) for k, v in (step.get("with") or {}).items()}
    if uses.startswith("actions/setup-python"):
        v = _version(w.get("python-version") or _read_version_file(files, w.get("python-version-file")), DEFAULT_PYTHON)
        return "python", f"python:{v}-slim"
    if uses.startswith("actions/setup-node"):
        v = _version(w.get("node-version") or _read_version_file(files, w.get("node-version-file")), DEFAULT_NODE)
        return "node", f"node:{'lts' if v.startswith('lts') else v}"
    if uses.startswith("actions/setup-java"):
        v = _version(w.get("java-version"), DEFAULT_JAVA)
        build = "maven:3-eclipse-temurin" if "pom.xml" in files else "eclipse-temurin"
        return "java", f"{build}-{v}" if build.startswith("maven") else f"{build}:{v}-jdk"
    if uses.startswith("actions/setup-go"):
        v = _version(w.get("go-version"), DEFAULT_GO)
        return "go", f"golang:{v}"
    return None


def _image_from_files(files: dict[str, bytes]) -> tuple[str, str]:
    if {"requirements.txt", "pyproject.toml", "setup.py"} & files.keys():
        return "python", f"python:{DEFAULT_PYTHON}-slim"
    if "package.json" in files:
        return "node", f"node:{DEFAULT_NODE}"
    if "go.mod" in files:
        return "go", f"golang:{DEFAULT_GO}"
    if "pom.xml" in files:
        return "java", f"maven:3-eclipse-temurin-{DEFAULT_JAVA}"
    return "generic", FALLBACK_IMAGE


def _find_job(jobs: dict[str, Any], job_name: str) -> tuple[str, dict[str, Any]]:
    wanted = _norm(job_name)
    base = _norm(re.sub(r"\s*\([^)]*\)\s*$", "", job_name))
    for key, job in jobs.items():
        if not isinstance(job, dict):
            continue
        names = {_norm(key), _norm(str(job.get("name") or ""))}
        names.add(_norm(EXPRESSION.sub("", str(job.get("name") or ""))))  # "Test ${{ matrix.v }}"
        if wanted in names or base in names:
            return str(key), job
    if len(jobs) == 1:
        key = next(iter(jobs))
        return str(key), jobs[key]
    raise PlanError(f"Job {job_name!r} not found in the workflow")


def step_display_name(step: dict[str, Any]) -> str:
    """The name GitHub shows for a step: its `name`, else "Run <first line>" / "Run <action>"."""
    if step.get("name"):
        return str(step["name"])
    if step.get("run"):
        return "Run " + str(step["run"]).strip().splitlines()[0]
    return "Run " + str(step.get("uses") or "step")


def plan_job(
    workflow_yaml: str,
    job_name: str,
    step_name: str | None,
    files: dict[str, bytes],
    sha: str | None = None,
) -> JobPlan:
    try:
        workflow = yaml.safe_load(workflow_yaml) or {}
    except yaml.YAMLError as exc:
        # An invalid workflow is itself the failure; the patched workflow must parse to be validated.
        raise PlanError(f"The workflow file is not valid YAML: {exc}") from exc
    if not isinstance(workflow, dict) or not isinstance(workflow.get("jobs"), dict):
        raise PlanError("The workflow has no jobs")
    key, job = _find_job(workflow["jobs"], job_name)

    runs_on = str(job.get("runs-on") or "")
    if any(os_name in runs_on.lower() for os_name in ("windows", "macos")):
        raise PlanError(f"The job runs on {runs_on}; only Linux jobs can be reproduced in the sandbox")
    if job.get("uses"):
        raise PlanError("The job calls a reusable workflow, which the sandbox cannot run")

    matrix = _matrix_values(job, job_name)
    resolve = _Resolver(matrix, {}, sha)
    env = _literal_env(workflow.get("env"), resolve)
    env.update(_literal_env(job.get("env"), resolve))
    resolve.env = env
    notes: list[str] = []

    defaults = ((workflow.get("defaults") or {}).get("run") or {}) | ((job.get("defaults") or {}).get("run") or {})
    default_dir = defaults.get("working-directory")
    default_shell = str(defaults.get("shell") or "bash")

    ecosystem, image, setup_step = "", "", None
    container = job.get("container")
    if container:
        image = resolve(str(container.get("image") if isinstance(container, dict) else container))
        ecosystem = "container"
    if job.get("services"):
        notes.append("Service containers (databases etc.) are not started in the sandbox; steps needing them may fail.")

    steps: list[StepPlan] = []
    wanted = _norm(step_name)
    for raw in job.get("steps") or []:
        if not isinstance(raw, dict):
            continue
        display = step_display_name(raw)
        if not image and (found := _image_from_setup(raw, resolve, files)):
            ecosystem, image = found
            setup_step = display
        condition = str(raw.get("if") or "")
        is_target = bool(wanted) and _norm(display) == wanted
        if raw.get("run") and not is_target and ("failure()" in condition or "cancelled()" in condition):
            continue
        if raw.get("run"):
            run = str(raw["run"])
            if "secrets." in run or "secrets." in str(raw.get("env") or ""):
                notes.append(f"Skipped step {display!r}: it needs secrets.")
            else:
                shell = str(raw.get("shell") or default_shell)
                if shell.split()[0] not in {"bash", "sh"}:
                    notes.append(f"Skipped step {display!r}: shell {shell!r} is not supported.")
                else:
                    step_env = _literal_env(raw.get("env"), resolve)
                    resolved = resolve(run)
                    steps.append(
                        StepPlan(
                            name=display,
                            run=resolved,
                            env=step_env,
                            workdir=resolve(str(raw.get("working-directory") or default_dir or "")) or None,
                            shell=shell.split()[0],
                            continue_on_error=bool(raw.get("continue-on-error")),
                        )
                    )
        if is_target and raw.get("run"):
            break  # later steps never ran in CI either; a failing setup action means: run them all

    if not image:
        ecosystem, image = _image_from_files(files)
        notes.append(f"No setup action found; using {image} based on the repository files.")
    if resolve.unresolved:
        notes.append("Expressions replaced with empty values: " + ", ".join(sorted(resolve.unresolved)))
    if not steps:
        raise PlanError("The job has no shell steps to run")
    return JobPlan(job=key, image=image, ecosystem=ecosystem, steps=steps, env=env, setup_step=setup_step, notes=notes)
