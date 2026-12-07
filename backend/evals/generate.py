"""Produce a case's failing CI log by running the broken sample repo's real CI steps in the sandbox."""

from dataclasses import dataclass

from app.sandbox.runner import DockerSandbox, Snapshot
from app.sandbox.workflow import JobPlan, plan_job
from evals.cases import WORKFLOW, EvalCase
from tests.fixtures.github_logs import Step, build_log

SETUP_OUTPUT = {
    "python": "Installed versions\n  Successfully set up CPython ({version})",
    "node": "Found in cache @ /opt/hostedtoolcache/node/{version}/x64",
}


class NotReproduced(Exception):
    """The breaking change did not make CI fail, so the case can't be used."""


@dataclass
class FailingRun:
    log: str
    job_name: str
    step_name: str
    plan: JobPlan


def _version(image: str) -> str:
    return image.partition(":")[2].removesuffix("-slim") or "latest"


def failing_run(case: EvalCase, sandbox: DockerSandbox) -> FailingRun:
    files = {path: content.encode() for path, content in case.files().items()}
    plan = plan_job(files[WORKFLOW].decode(), "test", None, files, sha="evalsha")
    result = sandbox.run(plan, Snapshot(files))
    failed = result.failed_step
    if result.passed or failed is None:
        raise NotReproduced(f"{case.name}: the change did not break CI")

    action = (plan.setup_step or "").removeprefix("Run ") or None
    steps = [Step("actions/checkout@v4", f"Syncing repository: eval/{case.repo}\nGetting Git version info")]
    version = _version(plan.image)
    if failed.name == plan.setup_step:  # the setup action could not provide that version
        steps.append(
            Step(
                action or "setup",
                f"Version {version} was not found in the local cache",
                exit_code=1,
                error_annotation=f"The version '{version}' with architecture 'x64' was not found for Ubuntu 24.04.",
            )
        )
    else:
        if action:
            steps.append(Step(action, SETUP_OUTPUT.get(plan.ecosystem, "Set up").format(version=version)))
        for planned, ran in zip(plan.steps, result.steps, strict=False):
            if ran.exit_code is None:
                break
            steps.append(Step(planned.run, ran.output or "", exit_code=ran.exit_code))
    return FailingRun(build_log(steps), plan.job, failed.name, plan)
