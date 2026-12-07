"""Check that a patch makes the failing CI step pass, before a human sees it.

Two modes (VALIDATION_MODE):
- sandbox: re-run the failing job's shell steps with the patch applied, in a Docker container.
- ci:      push the patch to a temporary `stabilizer/validate-...` branch and wait for the real CI.
           Needs a workflow that runs on pushes to any branch; the branch is deleted afterwards.
- off:     patches are only checked to apply (the Phase 3 behaviour).

A validator never raises: infrastructure problems become status "error" or "skipped", so a broken
sandbox can't stop a patch from reaching review. It just arrives unverified.
"""

import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any, Literal, Protocol

from app.config import get_settings
from app.log import get_logger
from app.providers.base import Provider, RepoRef
from app.sandbox.runner import DockerSandbox, RunResult, SandboxError, Snapshot
from app.sandbox.workflow import PlanError, plan_job
from app.triage.redact import redact

log = get_logger(__name__)

Status = Literal["verified", "failed", "skipped", "error"]
TAIL_LINES = 80


@dataclass
class ValidationResult:
    status: Status
    summary: str
    mode: str
    output: str = ""
    failed_step: str | None = None
    duration: float = 0.0
    image: str | None = None
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class Validator(Protocol):
    def __call__(self, state: dict[str, Any], files: list[dict[str, Any]]) -> ValidationResult: ...


def _tail(text: str, lines: int = TAIL_LINES) -> str:
    out = text.strip("\n").splitlines()
    clipped = out[-lines:]
    prefix = [f"... [{len(out) - lines} earlier lines]"] if len(out) > lines else []
    return redact("\n".join(prefix + clipped)).text


def describe_run(result: RunResult) -> tuple[Status, str, str, str | None]:
    """(status, summary, output, failed step) for a sandbox run."""
    if result.passed:
        ran = [s.name for s in result.steps if s.exit_code == 0]
        return "verified", f"Passed in the sandbox: {', '.join(ran)} ({result.duration:.0f}s)", "", None
    failed = result.failed_step
    if result.timed_out:
        summary = f"Timed out in the sandbox during {failed.name if failed else 'the job'}"
    elif failed:
        summary = f"Still failing in the sandbox at step {failed.name!r} (exit {failed.exit_code})"
    else:
        summary = f"The sandbox run failed (exit {result.exit_code})"
    return "failed", summary, _tail(failed.output if failed else ""), failed.name if failed else None


class SandboxValidator:
    def __init__(self, provider: Provider, repo: RepoRef, sandbox: DockerSandbox | None = None):
        self.provider, self.repo = provider, repo
        self.sandbox = sandbox or DockerSandbox()
        self._snapshots: dict[str, Snapshot] = {}

    def snapshot(self, sha: str) -> Snapshot:
        if sha not in self._snapshots:
            data = self.provider.download_archive(self.repo, sha)
            self._snapshots[sha] = Snapshot.from_tarball(data, get_settings().sandbox_max_repo_mb * 1_000_000)
        return self._snapshots[sha]

    def __call__(self, state: dict[str, Any], files: list[dict[str, Any]]) -> ValidationResult:
        workflow_path = state.get("workflow_path")
        if not workflow_path:
            return ValidationResult("skipped", "The run has no workflow file to reproduce", "sandbox")
        try:
            if not self.sandbox.available():
                return ValidationResult("skipped", "Docker is not available to the worker", "sandbox")
            snap = self.snapshot(state["commit_sha"]).with_changes({f["path"]: f["updated"] for f in files})
            workflow = snap.files.get(workflow_path)
            if workflow is None:
                return ValidationResult("skipped", f"{workflow_path} not found at the failing commit", "sandbox")
            plan = plan_job(
                workflow.decode(errors="replace"),
                state.get("job_name") or "",
                state.get("step_name"),
                snap.files,
                sha=state["commit_sha"],
            )
            result = self.sandbox.run(plan, snap)
        except PlanError as exc:
            return ValidationResult("skipped", f"Can't reproduce this job in the sandbox: {exc}", "sandbox")
        except SandboxError as exc:
            return ValidationResult("error", str(exc)[:300], "sandbox")
        except Exception as exc:  # never let validation break the analysis
            log.exception("sandbox.validate_failed", repo=self.repo.full_name)
            return ValidationResult("error", f"Sandbox error: {type(exc).__name__}: {exc}"[:300], "sandbox")
        status, summary, output, failed_step = describe_run(result)
        return ValidationResult(
            status, summary, "sandbox", output, failed_step, result.duration, result.image, result.notes
        )


class CIValidator:
    """Let the real CI judge the patch on a temporary branch."""

    def __init__(
        self,
        provider: Provider,
        repo: RepoRef,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.provider, self.repo, self.sleep, self.clock = provider, repo, sleep, clock
        self.attempt = 0

    def __call__(self, state: dict[str, Any], files: list[dict[str, Any]]) -> ValidationResult:
        from app.services.pr_status import aggregate_checks

        s = get_settings()
        self.attempt += 1
        branch = f"stabilizer/validate-{str(state.get('incident_id', ''))[:8]}-{self.attempt}"
        started = self.clock()
        try:
            sha = self.provider.commit_files(
                self.repo,
                state["commit_sha"],
                {f["path"]: f["updated"] for f in files},
                "CI Stabilizer: validate a proposed fix (temporary branch)",
            )
            self.provider.set_branch(self.repo, branch, sha)
            checks: list[dict[str, Any]] = []
            while self.clock() - started < s.ci_validation_timeout_seconds:
                self.sleep(s.ci_validation_poll_seconds)
                checks = self.provider.get_check_runs(self.repo, sha)
                if not checks and self.clock() - started > s.ci_validation_start_timeout_seconds:
                    return ValidationResult(
                        "skipped",
                        "CI did not start on the validation branch (the workflow must run on push to any branch)",
                        "ci",
                    )
                if checks and aggregate_checks(checks) != "pending":
                    break
            duration = round(self.clock() - started, 1)
            state_now = aggregate_checks(checks)
            names = ", ".join(f"{c['name']}: {c.get('conclusion') or c.get('status')}" for c in checks)
            if state_now == "success":
                return ValidationResult("verified", f"Passed on real CI ({names})", "ci", duration=duration)
            if state_now == "failure":
                failed = [c["name"] for c in checks if c.get("conclusion") not in {"success", "skipped", "neutral"}]
                return ValidationResult(
                    "failed",
                    f"Real CI still fails: {', '.join(failed)}",
                    "ci",
                    output=names,
                    failed_step=failed[0] if failed else None,
                    duration=duration,
                )
            return ValidationResult("skipped", "CI did not finish in time", "ci", output=names, duration=duration)
        except Exception as exc:
            log.exception("ci_validation.failed", repo=self.repo.full_name)
            return ValidationResult("error", f"CI validation error: {type(exc).__name__}: {exc}"[:300], "ci")
        finally:
            try:
                self.provider.delete_branch(self.repo, branch)
            except Exception:
                log.warning("ci_validation.cleanup_failed", branch=branch)


def make_validator(provider: Provider, repo: RepoRef) -> Validator | None:
    mode = get_settings().validation_mode
    if mode == "sandbox":
        return SandboxValidator(provider, repo)
    if mode == "ci":
        return CIValidator(provider, repo)
    return None


def patch_confidence(model_confidence: float | None, validation: str | None) -> float:
    """One number for the reviewer: the classifier's confidence adjusted by what validation showed."""
    c = model_confidence if model_confidence is not None else 0.5
    if validation == "verified":
        score = 0.5 + 0.5 * c
    elif validation == "failed":
        score = 0.25 * c
    else:  # applies only / skipped / error: unproven
        score = 0.75 * c
    return round(min(max(score, 0.0), 1.0), 2)
