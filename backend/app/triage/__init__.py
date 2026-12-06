"""Deterministic log triage: no LLM involved.

raw log -> clean -> redact -> find failing step -> error window + signature + category hint
"""

from collections.abc import Iterable
from dataclasses import dataclass

from app.db.models import FailureCategory
from app.triage.clean import clean_log
from app.triage.extract import ExcerptLine, error_signature, extract
from app.triage.redact import redact


@dataclass
class TriageResult:
    clean_log: str  # full log, cleaned and redacted (safe to store and show)
    section: str | None  # failing step as seen in the log
    excerpt: list[ExcerptLine | None]  # error window; None marks a gap
    primary_error: str | None  # the single most relevant error line
    signature: str
    category_hint: FailureCategory
    redactions: int

    def excerpt_text(self) -> str:
        """Excerpt as plain text with line numbers, the form given to the LLM."""
        out = []
        for line in self.excerpt:
            out.append("   ..." if line is None else f"{line.n:>6} | {line.text}")
        return "\n".join(out)

    def excerpt_json(self) -> list[dict[str, object] | None]:
        return [None if e is None else {"n": e.n, "text": e.text, "hl": e.highlight} for e in self.excerpt]


def triage_log(raw: str, known_secrets: Iterable[str] = (), max_lines: int = 250) -> TriageResult:
    redacted = redact("\n".join(clean_log(raw)), known_secrets)
    lines = redacted.text.split("\n")
    ex = extract(lines, max_lines=max_lines)
    return TriageResult(
        clean_log=redacted.text,
        section=ex.section,
        excerpt=ex.excerpt,
        primary_error=ex.primary_lines[0].removeprefix("##[error]") if ex.primary_lines else None,
        signature=error_signature(ex),
        category_hint=ex.category_hint,
        redactions=redacted.count,
    )


def excerpt_to_text(excerpt: list[dict[str, object] | None]) -> str:
    """Render a stored (JSON) excerpt as numbered text."""
    return "\n".join("   ..." if e is None else f"{e['n']:>6} | {e['text']}" for e in excerpt)
