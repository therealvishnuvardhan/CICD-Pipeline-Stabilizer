"""Find the failing step in a cleaned log and cut the error window out of it."""

import hashlib
import re
from dataclasses import dataclass, field

from app.db.models import FailureCategory
from app.triage.patterns import GH_ERROR_RE, GH_EXIT_CODE_RE, ErrorPattern, match_line

GROUP_RE = re.compile(r"^##\[group\](.*)$")
ENDGROUP = "##[endgroup]"
POST_STEP_RE = re.compile(r"^(?:Post job cleanup\.|Cleaning up orphan processes)")
TAIL_BEFORE_ERROR = 15  # lines kept right before GitHub's ##[error] marker


@dataclass
class Section:
    name: str
    start: int  # index of first line
    end: int  # index after last line


@dataclass
class ExcerptLine:
    n: int  # 1-based line number in the cleaned log
    text: str
    highlight: bool = False


@dataclass
class Extraction:
    section: str | None
    excerpt: list[ExcerptLine | None] = field(default_factory=list)  # None marks a gap
    primary: ErrorPattern | None = None
    primary_lines: list[str] = field(default_factory=list)
    category_hint: FailureCategory = FailureCategory.UNKNOWN


def split_sections(lines: list[str]) -> list[Section]:
    """GitHub job logs open each `run:`/`uses:` step with `##[group]Run <command>`."""
    sections: list[Section] = []
    current = Section("Set up job", 0, 0)
    for i, line in enumerate(lines):
        m = GROUP_RE.match(line)
        if m and m.group(1).startswith("Run "):
            current.end = i
            sections.append(current)
            current = Section(m.group(1)[4:].strip()[:120] or "Run", i, i)
        elif POST_STEP_RE.match(line):
            current.end = i
            sections.append(current)
            current = Section("Post job cleanup", i, i)
    current.end = len(lines)
    sections.append(current)
    return [s for s in sections if s.end > s.start]


def _header_end(lines: list[str], section: Section) -> int:
    """Index just after the `##[group]...##[endgroup]` block that echoes the command and env."""
    for i in range(section.start, min(section.end, section.start + 60)):
        if lines[i] == ENDGROUP:
            return i + 1
    return section.start


def find_failing_section(lines: list[str], sections: list[Section]) -> Section | None:
    for s in sections:
        if s.name == "Post job cleanup":
            continue
        if any(GH_ERROR_RE.match(lines[i]) for i in range(s.start, s.end)):
            return s
    # No GitHub marker (other CI systems, truncated logs): pick the section with the strongest errors.
    best, best_score = None, 0
    for s in sections:
        score = sum((p.priority if (p := match_line(lines[i])) else 0) for i in range(s.start, s.end))
        if score > best_score:
            best, best_score = s, score
    return best or (sections[-1] if sections else None)


def extract(lines: list[str], max_lines: int = 250) -> Extraction:
    sections = split_sections(lines)
    section = find_failing_section(lines, sections)
    if section is None:
        return Extraction(section=None)

    body_start = _header_end(lines, section)
    matches: list[tuple[int, ErrorPattern]] = []
    error_markers: list[int] = []
    for i in range(body_start, section.end):
        if GH_ERROR_RE.match(lines[i]):
            error_markers.append(i)
            if not GH_EXIT_CODE_RE.match(lines[i]) and (p := match_line(lines[i][9:])):
                matches.append((i, p))
            continue
        if p := match_line(lines[i]):
            matches.append((i, p))

    # Windows of context around every match, plus the lines right before GitHub's error marker.
    windows: list[tuple[int, int]] = []
    if section.start != body_start:
        windows.append((section.start, section.start + 1))  # "Run <command>" line
    for i, p in matches:
        windows.append((max(body_start, i - p.before), min(section.end, i + p.after + 1)))
    for i in error_markers:
        windows.append((max(body_start, i - TAIL_BEFORE_ERROR), i + 1))
    if not matches and not error_markers:
        windows.append((max(body_start, section.end - 40), section.end))

    merged: list[list[int]] = []
    for start, end in sorted(windows):
        if merged and start <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])

    highlight = {i for i, _ in matches} | set(error_markers)
    excerpt: list[ExcerptLine | None] = []
    total = 0
    for start, end in merged:
        if total >= max_lines:
            break
        end = min(end, start + max_lines - total)
        if excerpt:
            excerpt.append(None)
        excerpt.extend(ExcerptLine(i + 1, lines[i], i in highlight) for i in range(start, end))
        total += end - start

    primary = max((p for _, p in matches), key=lambda p: p.priority, default=None)
    primary_lines = [lines[i] for i, p in matches if p is primary][:3]
    if not primary_lines and error_markers:
        primary_lines = [lines[error_markers[0]]]
    return Extraction(
        section=section.name,
        excerpt=excerpt,
        primary=primary,
        primary_lines=primary_lines,
        category_hint=primary.category if primary else FailureCategory.UNKNOWN,
    )


# --- signatures ------------------------------------------------------------------------------

_NORMALISE = [
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<uuid>"),
    (re.compile(r"\b[0-9a-f]{7,64}\b"), "<hex>"),
    (re.compile(r"\d+(?:\.\d+)?\s?(?:ms|s|sec|seconds|m|min)\b"), "<duration>"),
    (re.compile(r"(?:/tmp|/home/runner/work|/opt/hostedtoolcache)/\S*"), "<path>"),
    (re.compile(r"\d+"), "<n>"),
    (re.compile(r"\s+"), " "),
]


def normalise(line: str) -> str:
    line = line.removeprefix("##[error]").strip()
    for rx, repl in _NORMALISE:
        line = rx.sub(repl, line)
    return line[:300]


def error_signature(extraction: Extraction) -> str:
    """A stable description of *what* failed, independent of timestamps, line numbers and paths."""
    lines = sorted({normalise(line) for line in extraction.primary_lines})
    head = extraction.primary.name if extraction.primary else "unknown"
    return f"{head}: " + " | ".join(lines) if lines else head


def fingerprint(repo: str, workflow: str, job: str, signature: str) -> str:
    return hashlib.sha256(f"{repo}\n{workflow}\n{job}\n{signature}".encode()).hexdigest()[:32]
