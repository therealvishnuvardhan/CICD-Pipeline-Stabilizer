"""Apply search/replace edits to file contents, enforce patch policy, and render a unified diff.

The model never writes line numbers: it quotes the exact text it wants to change and we compute
the diff ourselves. A patch "applies" when every quoted text is found exactly once.
"""

import difflib
import fnmatch
from dataclasses import dataclass, field

from app.agent.schemas import PatchPlan

DENY_PATTERNS = ["*.env", ".env*", "*.pem", "*.key", "*secret*", "*credential*", "**/id_rsa*", "CODEOWNERS",
                 ".github/CODEOWNERS"]  # fmt: skip
HIGH_RISK_PATTERNS = [".github/workflows/*", "Dockerfile*", "**/Dockerfile*", "*deploy*", "**/*deploy*"]


class PatchError(ValueError):
    pass


@dataclass
class PatchResult:
    diff: str
    files_changed: list[str]
    changed_lines: int
    risk_level: str
    notes: list[str] = field(default_factory=list)
    files: list[dict[str, str | None]] = field(default_factory=list)  # [{path, original, updated}]


def _matches(path: str, patterns: list[str]) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(path, p) or fnmatch.fnmatch(name, p) for p in patterns)


def _check_path(path: str) -> str:
    path = path.strip().lstrip("/")
    if not path or ".." in path.split("/"):
        raise PatchError(f"{path or '(empty)'}: paths must stay inside the repository.")
    if _matches(path, DENY_PATTERNS):
        raise PatchError(f"{path}: editing secrets, keys or ownership files is not allowed.")
    return path


def apply_edits(
    plan: PatchPlan, originals: dict[str, str | None], max_files: int = 5, max_changed_lines: int = 200
) -> PatchResult:
    """`originals` maps each path to its current content (None if the file does not exist)."""
    if not plan.edits:
        raise PatchError("The patch contains no edits.")

    updated: dict[str, str] = {}
    for edit in plan.edits:
        path = _check_path(edit.path)
        current = updated.get(path, originals.get(path))
        if current is None:
            if edit.search:
                raise PatchError(f"{path}: file does not exist, so `search` must be empty to create it.")
            updated[path] = edit.replace
            continue
        if not edit.search:
            raise PatchError(f"{path}: file exists; `search` must quote the text to replace.")
        count = current.count(edit.search)
        if count == 0:
            raise PatchError(
                f"{path}: the `search` text was not found. Copy it exactly from the file, including indentation."
            )
        if count > 1:
            raise PatchError(f"{path}: the `search` text appears {count} times. Include more surrounding lines.")
        updated[path] = current.replace(edit.search, edit.replace, 1)
    return build_patch(originals, updated, plan.risk_level, max_files, max_changed_lines)


def build_patch(
    originals: dict[str, str | None],
    updated: dict[str, str],
    risk_level: str = "medium",
    max_files: int = 5,
    max_changed_lines: int = 200,
) -> PatchResult:
    """Policy checks and unified diff for a set of new file contents. Also used for edits made in the UI."""
    diff_parts: list[str] = []
    changed = 0
    files: list[dict[str, str | None]] = []
    for raw_path, new in updated.items():
        path = _check_path(raw_path)
        old = originals.get(path)
        if old == new:
            continue
        old_lines = (old or "").splitlines(keepends=True)
        new_lines = new.splitlines(keepends=True)
        for lines in (old_lines, new_lines):
            if lines and not lines[-1].endswith("\n"):
                lines[-1] += "\n\\ No newline at end of file\n"
        hunk = list(
            difflib.unified_diff(
                old_lines, new_lines, fromfile="/dev/null" if old is None else f"a/{path}", tofile=f"b/{path}", n=3
            )
        )
        changed += sum(1 for line in hunk if line[:1] in "+-" and not line.startswith(("+++", "---")))
        diff_parts.append("".join(hunk))
        files.append({"path": path, "original": old, "updated": new})

    if not files:
        raise PatchError("The edits do not change anything.")
    if len(files) > max_files:
        raise PatchError(f"The patch changes {len(files)} files; the limit is {max_files}. Keep it minimal.")
    if changed > max_changed_lines:
        raise PatchError(f"The patch changes {changed} lines; the limit is {max_changed_lines}. Keep it minimal.")

    risk = risk_level
    notes = []
    paths = [str(f["path"]) for f in files]
    if any(_matches(p, HIGH_RISK_PATTERNS) for p in paths):
        risk = "high"
        notes.append("Touches CI, Docker or deployment files.")
    return PatchResult(
        diff="".join(diff_parts), files_changed=paths, changed_lines=changed, risk_level=risk, notes=notes, files=files
    )
