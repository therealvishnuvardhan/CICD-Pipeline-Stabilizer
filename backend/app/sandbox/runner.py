"""Run a job plan in a throwaway Docker container.

Isolation and limits (per run):
- a fresh container from the plan's image, removed afterwards; nothing is bind-mounted from the host
  (the repository is copied in with put_archive),
- CPU, memory, process-count and wall-clock limits; all Linux capabilities dropped except the few
  package managers need as root, and no-new-privileges,
- network on by default (installing dependencies needs it); SANDBOX_NETWORK=false turns it off,
- optional shared package caches (pip, npm) in named volumes, for speed.

The worker talks to Docker through its socket. Whoever can use that socket controls the host, so
the worker is a trusted component: see the security notes in the README.
"""

import io
import shlex
import tarfile
import time
from dataclasses import dataclass, field
from typing import Any

from app.config import get_settings
from app.log import get_logger
from app.sandbox.workflow import JobPlan

log = get_logger(__name__)

STEP_MARK = "::stabilizer-step::"
EXIT_MARK = "::stabilizer-exit::"
MAX_LOG_BYTES = 400_000
CACHES = {"stabilizer-pip-cache": "/root/.cache/pip", "stabilizer-npm-cache": "/root/.npm"}
CAPABILITIES = ["CHOWN", "DAC_OVERRIDE", "FOWNER", "SETUID", "SETGID", "KILL"]


class SandboxError(RuntimeError):
    """The sandbox itself failed (Docker unreachable, pull error that is not 'not found', ...)."""


@dataclass
class StepResult:
    name: str
    exit_code: int | None  # None: the step never ran
    output: str


@dataclass
class RunResult:
    exit_code: int
    steps: list[StepResult]
    duration: float
    timed_out: bool = False
    image: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.exit_code == 0 and not self.timed_out

    @property
    def failed_step(self) -> StepResult | None:
        return next((s for s in self.steps if s.exit_code not in (0, None)), None)


@dataclass
class Snapshot:
    """A repository's files at one commit: path -> (content, mode)."""

    files: dict[str, bytes] = field(default_factory=dict)
    modes: dict[str, int] = field(default_factory=dict)

    @classmethod
    def from_tarball(cls, data: bytes, max_bytes: int) -> "Snapshot":
        snap, total = cls(), 0
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tar:
            for member in tar:
                if not member.isfile():
                    continue
                parts = member.name.split("/", 1)  # GitHub archives wrap everything in "<owner>-<repo>-<sha>/"
                if len(parts) < 2 or not parts[1]:
                    continue
                total += member.size
                if total > max_bytes:
                    raise SandboxError(f"Repository is larger than the sandbox limit ({max_bytes // 1_000_000} MB)")
                handle = tar.extractfile(member)
                if handle is not None:
                    snap.files[parts[1]] = handle.read()
                    snap.modes[parts[1]] = member.mode
        return snap

    def with_changes(self, changes: dict[str, str | None]) -> "Snapshot":
        files, modes = dict(self.files), dict(self.modes)
        for path, content in changes.items():
            if content is None:
                files.pop(path, None)
            else:
                files[path] = content.encode()
                modes.setdefault(path, 0o644)
        return Snapshot(files, modes)


def _script(plan: JobPlan) -> str:
    """One shell script that runs every step in its own subshell and marks where each starts and ends."""
    lines = ["#!/bin/sh", "cd /workspace"]
    for i, step in enumerate(plan.steps):
        workdir = "/workspace/" + step.workdir.strip("/") if step.workdir else "/workspace"
        exports = " ".join(f"export {k}={shlex.quote(v)};" for k, v in step.env.items())
        runner = "bash --noprofile --norc -eo pipefail" if step.shell == "bash" else "sh -e"
        lines += [
            f"echo '{STEP_MARK}{i}'",
            f"( cd {shlex.quote(workdir)} && {exports} "
            f"if [ {shlex.quote(step.shell)} = bash ] && ! command -v bash >/dev/null; "
            f"then sh -e /stabilizer/step-{i}.sh; else {runner} /stabilizer/step-{i}.sh; fi ) 2>&1",
            "code=$?",
            f"echo '{EXIT_MARK}{i}:'$code",
        ]
        if not step.continue_on_error:
            lines.append('[ "$code" -eq 0 ] || exit "$code"')
    lines.append("exit 0")
    return "\n".join(lines) + "\n"


def _archive(plan: JobPlan, snapshot: Snapshot) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:

        def add(name: str, data: bytes, mode: int = 0o644) -> None:
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(data), mode, int(time.time())
            tar.addfile(info, io.BytesIO(data))

        for path, data in snapshot.files.items():
            add(f"workspace/{path}", data, snapshot.modes.get(path, 0o644))
        add("stabilizer/run.sh", _script(plan).encode(), 0o755)
        for i, step in enumerate(plan.steps):
            add(f"stabilizer/step-{i}.sh", step.run.encode(), 0o755)
    return buf.getvalue()


def parse_output(plan: JobPlan, output: str) -> list[StepResult]:
    results = [StepResult(s.name, None, "") for s in plan.steps]
    current: int | None = None
    chunks: dict[int, list[str]] = {}
    for line in output.splitlines():
        if line.startswith(STEP_MARK):
            current = int(line[len(STEP_MARK) :])
            chunks[current] = []
        elif line.startswith(EXIT_MARK):
            index, _, code = line[len(EXIT_MARK) :].partition(":")
            if index.isdigit() and int(index) < len(results):
                results[int(index)].exit_code = int(code) if code.strip().lstrip("-").isdigit() else 1
            current = None
        elif current is not None:
            chunks[current].append(line)
    for i, lines in chunks.items():
        if i < len(results):
            results[i].output = "\n".join(lines)
            if results[i].exit_code is None:  # killed mid-step (timeout)
                results[i].exit_code = 137
    return results


class DockerSandbox:
    def __init__(self, client: Any = None):
        self._client = client

    def _docker(self) -> Any:
        if self._client is None:
            import docker

            try:
                self._client = docker.from_env(timeout=30)
            except Exception as exc:
                raise SandboxError(f"Docker is not reachable from the worker: {exc}") from exc
        return self._client

    def available(self) -> bool:
        try:
            self._docker().ping()
            return True
        except Exception:
            return False

    def _ensure_image(self, image: str) -> str | None:
        """Pull the image if needed. Returns an error message when the image does not exist."""
        import docker.errors

        client = self._docker()
        try:
            client.images.get(image)
            return None
        except docker.errors.ImageNotFound:
            pass
        name, _, tag = image.partition(":")
        try:
            log.info("sandbox.pull", image=image)
            client.images.pull(name, tag=tag or "latest")
            return None
        except (docker.errors.ImageNotFound, docker.errors.NotFound) as exc:
            return f"Image {image} does not exist ({exc.explanation or exc})"
        except docker.errors.APIError as exc:
            text = str(exc).lower()
            if "manifest unknown" in text or "not found" in text or "does not exist" in text:
                return f"Image {image} does not exist ({exc.explanation or exc})"
            raise SandboxError(f"Could not pull {image}: {exc}") from exc

    def run(self, plan: JobPlan, snapshot: Snapshot) -> RunResult:
        import docker.errors
        import requests

        s = get_settings()
        started = time.monotonic()
        missing = self._ensure_image(plan.image)
        if missing:  # behaves like the setup action failing in CI (e.g. python-version: "3.99")
            setup = StepResult(plan.setup_step or "Set up job", 1, missing)
            return RunResult(1, [setup] + [StepResult(st.name, None, "") for st in plan.steps], 0.0, image=plan.image)

        client = self._docker()
        volumes = {name: {"bind": path, "mode": "rw"} for name, path in CACHES.items()} if s.sandbox_cache else {}
        try:
            container = client.containers.create(
                plan.image,
                command=["sh", "/stabilizer/run.sh"],
                working_dir="/workspace",
                environment={"CI": "true", "GITHUB_ACTIONS": "true", "HOME": "/root", **plan.env},
                labels={"stabilizer.sandbox": "1"},
                mem_limit=s.sandbox_memory,
                memswap_limit=s.sandbox_memory,
                nano_cpus=int(s.sandbox_cpus * 1e9),
                pids_limit=1024,
                network_disabled=not s.sandbox_network,
                cap_drop=["ALL"],
                cap_add=CAPABILITIES,
                security_opt=["no-new-privileges"],
                volumes=volumes,
                user="0",
            )
        except docker.errors.APIError as exc:
            raise SandboxError(f"Could not create the sandbox container: {exc}") from exc

        timed_out = False
        try:
            container.put_archive("/", _archive(plan, snapshot))
            container.start()
            try:
                exit_code = int(container.wait(timeout=s.sandbox_timeout_seconds).get("StatusCode", 1))
            except (requests.exceptions.ReadTimeout, requests.exceptions.ConnectionError):
                timed_out = True
                container.kill()
                exit_code = 124
            raw = container.logs(stdout=True, stderr=True)
            output = raw[-MAX_LOG_BYTES:].decode(errors="replace")
        except docker.errors.APIError as exc:
            raise SandboxError(f"The sandbox run failed: {exc}") from exc
        finally:
            try:
                container.remove(force=True)
            except Exception:
                log.warning("sandbox.cleanup_failed", container=getattr(container, "id", "?"))

        steps = parse_output(plan, output)
        if timed_out:
            running = next((st for st in steps if st.exit_code in (None, 137)), None)
            if running:
                running.exit_code = 124
                running.output += f"\n[sandbox] Timed out after {s.sandbox_timeout_seconds}s"
        duration = round(time.monotonic() - started, 1)
        log.info("sandbox.run", image=plan.image, exit_code=exit_code, seconds=duration, timed_out=timed_out)
        return RunResult(exit_code, steps, duration, timed_out=timed_out, image=plan.image, notes=list(plan.notes))
