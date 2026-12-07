"""Phase 4: patch validation. Workflow planning, the Docker runner (with a fake Docker), both validators,
and the agent's validate-and-retry loop."""

import io
import tarfile
import uuid
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

import app.services.analysis
from app.db.models import PatchProposal
from app.providers.base import RepoRef
from app.sandbox.runner import STEP_MARK, DockerSandbox, RunResult, SandboxError, Snapshot, StepResult, parse_output
from app.sandbox.validate import CIValidator, SandboxValidator, ValidationResult, patch_confidence
from app.sandbox.workflow import PlanError, plan_job
from app.services.analysis import run_analysis
from app.services.ingest import ingest_run
from tests.fakes import FakeProvider
from tests.fixtures.github_logs import CASES
from tests.test_agent import CODE_BUG, DIAGNOSIS, GOOD_PATCH, TEST_FILE, ScriptedLLM

REPO = RepoRef("github", "octo", "app")

PY_WORKFLOW = """
name: CI
on: [push, pull_request]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - name: Install dependencies
        run: pip install -r requirements.txt
      - name: Lint
        run: ruff check .
      - name: Test
        run: pytest -q
"""


# --- planning -------------------------------------------------------------------------------------


def test_plan_runs_steps_up_to_the_failing_one() -> None:
    plan = plan_job(PY_WORKFLOW, "test", "Lint", {})
    assert plan.image == "python:3.12-slim" and plan.ecosystem == "python"
    assert [s.name for s in plan.steps] == ["Install dependencies", "Lint"]
    assert plan.setup_step == "Run actions/setup-python@v5"


def test_plan_resolves_matrix_values_from_the_job_name() -> None:
    workflow = """
jobs:
  test:
    name: Tests
    runs-on: ubuntu-latest
    strategy:
      matrix:
        python-version: ["3.11", "3.12"]
    steps:
      - uses: actions/setup-python@v5
        with: {python-version: "${{ matrix.python-version }}"}
      - run: echo "on ${{ matrix.python-version }} ${{ github.event_name }}"
"""
    plan = plan_job(workflow, "Tests (3.12)", None, {})
    assert plan.image == "python:3.12-slim"
    assert plan.steps[0].name.startswith("Run echo") and "on 3.12" in plan.steps[0].run


def test_plan_falls_back_to_repository_files_and_skips_secret_steps() -> None:
    workflow = """
jobs:
  build:
    runs-on: ubuntu-latest
    defaults: {run: {working-directory: web}}
    steps:
      - run: npm test
      - name: Publish
        run: npm publish
        env: {NODE_AUTH_TOKEN: "${{ secrets.NPM_TOKEN }}"}
"""
    plan = plan_job(workflow, "build", None, {"package.json": b"{}"})
    assert plan.image == "node:22"
    assert [s.name for s in plan.steps] == ["Run npm test"] and plan.steps[0].workdir == "web"
    assert any("secrets" in n for n in plan.notes)


def test_a_failing_setup_action_runs_every_shell_step() -> None:
    plan = plan_job(PY_WORKFLOW.replace('"3.12"', '"3.99"'), "test", "Run actions/setup-python@v5", {})
    assert plan.image == "python:3.99-slim" and len(plan.steps) == 3


@pytest.mark.parametrize(
    ("workflow", "message"),
    [
        ("jobs:\n  t:\n    runs-on: windows-latest\n    steps:\n      - run: dir\n", "only Linux"),
        ("jobs: [", "not valid YAML"),
        ("jobs:\n  t:\n    uses: org/repo/.github/workflows/x.yml@main\n", "reusable"),
        ("jobs:\n  a: {runs-on: x, steps: [{run: a}]}\n  b: {runs-on: x, steps: [{run: b}]}\n", "not found"),
    ],
)
def test_plan_errors(workflow: str, message: str) -> None:
    with pytest.raises(PlanError, match=message):
        plan_job(workflow, "nope", None, {})


def test_container_jobs_use_their_image() -> None:
    plan = plan_job(
        "jobs:\n  t:\n    runs-on: x\n    container: rust:1.83\n    steps: [{run: cargo test}]\n", "t", None, {}
    )
    assert plan.image == "rust:1.83"


# --- runner ---------------------------------------------------------------------------------------


def test_parse_output_splits_steps() -> None:
    plan = plan_job(PY_WORKFLOW, "test", "Test", {})
    out = f"{STEP_MARK}0\ninstalled\n::stabilizer-exit::0:0\n{STEP_MARK}1\nAll checks passed\n::stabilizer-exit::1:0\n"
    out += f"{STEP_MARK}2\nFAILED test_add\n::stabilizer-exit::2:1\n"
    steps = parse_output(plan, out)
    assert [s.exit_code for s in steps] == [0, 0, 1] and steps[2].output == "FAILED test_add"


def test_snapshot_from_archive_strips_the_top_folder_and_applies_changes() -> None:
    gh = FakeProvider(files={"a.py": "x = 1\n", "pkg/b.py": "y = 2\n"})
    snap = Snapshot.from_tarball(gh.download_archive(REPO, "abc1234"), 10_000_000)
    assert set(snap.files) == {"a.py", "pkg/b.py"}
    changed = snap.with_changes({"a.py": "x = 2\n", "new.txt": "n"})
    assert changed.files["a.py"] == b"x = 2\n" and "new.txt" in changed.files and snap.files["a.py"] == b"x = 1\n"
    with pytest.raises(SandboxError, match="larger"):
        Snapshot.from_tarball(gh.download_archive(REPO, "abc1234"), 5)


class FakeContainer:
    def __init__(self, output: str, status: int):
        self.output, self.status = output, status
        self.archive: bytes = b""
        self.removed = False

    def put_archive(self, path: str, data: bytes) -> None:
        self.archive = data

    def start(self) -> None:
        pass

    def wait(self, timeout: int) -> dict[str, int]:
        return {"StatusCode": self.status}

    def logs(self, stdout: bool, stderr: bool) -> bytes:
        return self.output.encode()

    def kill(self) -> None:
        pass

    def remove(self, force: bool) -> None:
        self.removed = True


class FakeDocker:
    def __init__(self, container: FakeContainer, images: set[str]):
        self.container, self.known = container, images
        self.create_kwargs: dict[str, Any] = {}
        outer = self

        class Images:
            def get(self, image: str) -> None:
                import docker.errors

                if image not in outer.known:
                    raise docker.errors.ImageNotFound("missing")

            def pull(self, name: str, tag: str) -> None:
                import docker.errors

                raise docker.errors.NotFound("manifest unknown")

        class Containers:
            def create(self, image: str, **kwargs: Any) -> FakeContainer:
                outer.create_kwargs = {"image": image, **kwargs}
                return outer.container

        self.images, self.containers = Images(), Containers()

    def ping(self) -> bool:
        return True


def test_docker_sandbox_runs_with_limits_and_cleans_up() -> None:
    plan = plan_job(PY_WORKFLOW, "test", "Lint", {})
    output = f"{STEP_MARK}0\nok\n::stabilizer-exit::0:0\n{STEP_MARK}1\nAll checks passed!\n::stabilizer-exit::1:0\n"
    container = FakeContainer(output, 0)
    fake = FakeDocker(container, {"python:3.12-slim"})

    result = DockerSandbox(fake).run(plan, Snapshot({"app.py": b"print(1)\n"}))

    assert result.passed and [s.exit_code for s in result.steps] == [0, 0]
    kw = fake.create_kwargs
    assert kw["cap_drop"] == ["ALL"] and "no-new-privileges" in kw["security_opt"]
    assert kw["mem_limit"] == "2g" and kw["nano_cpus"] == 2_000_000_000 and kw["pids_limit"] == 1024
    assert container.removed
    with tarfile.open(fileobj=io.BytesIO(container.archive)) as tar:
        names = tar.getnames()
    assert {"workspace/app.py", "stabilizer/run.sh", "stabilizer/step-0.sh"} <= set(names)


def test_missing_image_is_reported_as_the_setup_step_failing() -> None:
    plan = plan_job(PY_WORKFLOW.replace('"3.12"', '"3.99"'), "test", None, {})
    result = DockerSandbox(FakeDocker(FakeContainer("", 0), set())).run(plan, Snapshot())
    assert not result.passed and result.failed_step is not None
    assert result.failed_step.name == "Run actions/setup-python@v5" and "does not exist" in result.failed_step.output


# --- validators -----------------------------------------------------------------------------------


class FakeSandbox:
    def __init__(self, results: list[RunResult], available: bool = True):
        self.results, self._available = results, available
        self.snapshots: list[Snapshot] = []

    def available(self) -> bool:
        return self._available

    def run(self, plan: Any, snapshot: Snapshot) -> RunResult:
        self.snapshots.append(snapshot)
        return self.results.pop(0)


def _state() -> dict[str, Any]:
    return {
        "incident_id": "1234abcd-0000",
        "commit_sha": "abc1234",
        "workflow_path": ".github/workflows/ci.yml",
        "job_name": "test",
        "step_name": "Test",
    }


def _repo() -> FakeProvider:
    return FakeProvider(files={".github/workflows/ci.yml": PY_WORKFLOW, "tests/test_core.py": "assert 1 == 2\n"})


PASSED = RunResult(0, [StepResult("Test", 0, "1 passed")], 3.0, image="python:3.12-slim")
FAILED = RunResult(1, [StepResult("Test", 1, "E   assert 1 == 2\n1 failed")], 3.0, image="python:3.12-slim")


def test_sandbox_validator_runs_the_patched_repository() -> None:
    sandbox = FakeSandbox([PASSED])
    files = [{"path": "tests/test_core.py", "original": "assert 1 == 2\n", "updated": "assert 1 == 1\n"}]

    result = SandboxValidator(_repo(), REPO, sandbox)(_state(), files)  # type: ignore[arg-type]

    assert result.status == "verified" and "Passed" in result.summary
    assert sandbox.snapshots[0].files["tests/test_core.py"] == b"assert 1 == 1\n"


def test_sandbox_validator_reports_the_failing_step_output() -> None:
    result = SandboxValidator(_repo(), REPO, FakeSandbox([FAILED]))(_state(), [])  # type: ignore[arg-type]
    assert result.status == "failed" and result.failed_step == "Test" and "assert 1 == 2" in result.output


def test_sandbox_validator_skips_when_docker_is_missing() -> None:
    result = SandboxValidator(_repo(), REPO, FakeSandbox([], available=False))(_state(), [])  # type: ignore[arg-type]
    assert result.status == "skipped"


def test_ci_validator_uses_a_temporary_branch(monkeypatch: pytest.MonkeyPatch) -> None:
    gh = _repo()
    gh.check_runs["commit1"] = [{"name": "CI", "status": "completed", "conclusion": "success"}]
    clock = iter(range(0, 10_000, 30))

    result = CIValidator(gh, REPO, sleep=lambda _: None, clock=lambda: float(next(clock)))(  # type: ignore[arg-type]
        _state(), [{"path": "a.py", "original": None, "updated": "x"}]
    )

    assert result.status == "verified" and result.mode == "ci"
    assert gh.commits["commit1"]["parent"] == "abc1234"
    assert gh.deleted_branches == ["stabilizer/validate-1234abcd-1"]


def test_ci_validator_gives_up_when_ci_never_starts() -> None:
    gh = _repo()
    clock = iter(range(0, 10_000, 60))
    result = CIValidator(gh, REPO, sleep=lambda _: None, clock=lambda: float(next(clock)))(_state(), [])  # type: ignore[arg-type]
    assert result.status == "skipped" and "did not start" in result.summary and gh.deleted_branches


def test_confidence_combines_model_and_validation() -> None:
    assert patch_confidence(0.8, "verified") == 0.9
    assert patch_confidence(0.8, "failed") == 0.2
    assert patch_confidence(0.8, None) == 0.6


# --- the agent's validate-and-retry loop -----------------------------------------------------------


class ScriptedValidator:
    def __init__(self, statuses: list[str]):
        self.statuses = statuses
        self.calls = 0

    def __call__(self, state: dict[str, Any], files: list[dict[str, Any]]) -> ValidationResult:
        self.calls += 1
        status = self.statuses.pop(0)
        output = "E   assert 5 == 7" if status == "failed" else ""
        return ValidationResult(status, f"sandbox said {status}", "sandbox", output=output, failed_step="Test")  # type: ignore[arg-type]


@pytest.fixture
def setup(session_factory: sessionmaker[Session]) -> tuple[FakeProvider, uuid.UUID]:
    gh = FakeProvider(
        files={"tests/test_core.py": TEST_FILE, "calculator/core.py": "def add(a, b):\n    return a + b\n"}
    )
    gh.add_failed_run(1, CASES[0].log)
    with session_factory() as s:
        return gh, ingest_run(s, gh, REPO, 1).created[0]


@pytest.fixture
def validator(monkeypatch: pytest.MonkeyPatch) -> Any:
    holder: dict[str, ScriptedValidator] = {}

    def install(statuses: list[str]) -> ScriptedValidator:
        holder["v"] = ScriptedValidator(statuses)
        monkeypatch.setattr(app.services.analysis, "make_validator", lambda *_: holder["v"])
        return holder["v"]

    return install


def _patches(session_factory: sessionmaker[Session], incident_id: uuid.UUID) -> list[PatchProposal]:
    with session_factory() as s:
        return list(s.scalars(select(PatchProposal).where(PatchProposal.incident_id == incident_id)).all())


def test_failed_validation_is_fed_back_and_retried(
    session_factory: sessionmaker[Session], setup: Any, validator: Any
) -> None:
    gh, incident_id = setup
    v = validator(["failed", "verified"])
    llm = ScriptedLLM([CODE_BUG, DIAGNOSIS, GOOD_PATCH, GOOD_PATCH])

    incident = run_analysis(session_factory, incident_id, gh, llm)

    assert v.calls == 2 and "assert 5 == 7" in llm.prompts[-1]  # the retry saw the sandbox output
    assert incident.analysis is not None and incident.analysis["patch_attempts"] == 2
    (patch,) = _patches(session_factory, incident_id)
    assert patch.validation_status == "verified" and patch.rationale["confidence"] == 0.95


def test_patch_that_never_validates_still_reaches_review(
    session_factory: sessionmaker[Session], setup: Any, validator: Any
) -> None:
    gh, incident_id = setup
    validator(["failed", "failed", "failed"])
    llm = ScriptedLLM([CODE_BUG, DIAGNOSIS, GOOD_PATCH, GOOD_PATCH, GOOD_PATCH])

    run_analysis(session_factory, incident_id, gh, llm)

    (patch,) = _patches(session_factory, incident_id)
    assert patch.validation_status == "failed" and "assert 5 == 7" in (patch.validation_output or "")
    assert patch.rationale["confidence"] < 0.3
