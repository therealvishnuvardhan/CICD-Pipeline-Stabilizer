"""Secret redaction. Runs on every log before it is stored or sent to an LLM.

Layers, from most to least specific:
1. Known values (e.g. our own configured secrets) are replaced verbatim.
2. Patterns for well-known credential formats (GitHub, AWS, Google, Slack, JWT, private keys...).
3. Credentials in URLs and `password=` / `token:` style assignments.
4. High-entropy tokens that look random (base64-ish strings with mixed character classes).

Git SHAs and other plain hex strings are deliberately left alone: they are needed for diagnosis
and cannot reach the entropy threshold (hex has at most 4 bits of entropy per character).
"""

import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

MASK = "[REDACTED]"


@dataclass(frozen=True)
class _Rule:
    name: str
    pattern: re.Pattern[str]
    group: int = 0  # which group holds the secret (0 = whole match)


RULES: list[_Rule] = [
    _Rule(
        "private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S)
    ),
    _Rule("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{60,255})\b")),
    _Rule("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    _Rule(
        "aws_secret_key",
        re.compile(r"(?i)aws_?secret_?access_?key[\"']?\s*[:=]\s*[\"']?([A-Za-z0-9/+=]{40})"),
        group=1,
    ),
    _Rule("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    _Rule("slack_token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b")),
    _Rule("stripe_key", re.compile(r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}\b")),
    _Rule("npm_token", re.compile(r"\bnpm_[A-Za-z0-9]{36}\b")),
    _Rule("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    _Rule("bearer", re.compile(r"(?i)\b(?:bearer|token)\s+([A-Za-z0-9._~+/=-]{20,})"), group=1),
    _Rule("url_credentials", re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://[^/\s:@]+:)([^@\s/]+)(@)"), group=2),
    _Rule(
        "assignment",
        re.compile(
            r"(?i)\b[\w.-]*(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|auth|credential)s?[\w.-]*"
            r"[\"']?\s*(?:=|:(?!:))\s*[\"']?([^\s\"',;:]{6,})"
        ),
        group=1,
    ),
]

_NOT_SECRETS = {"bearer", "basic", "token", "required", "optional", "enabled", "disabled", "<none>"}

_TOKEN_RE = re.compile(r"(?<![\w/.-])[A-Za-z0-9+_=-]{32,}(?![\w/.-])")  # not part of a file path
_ENTROPY_THRESHOLD = 4.3


def _entropy(s: str) -> float:
    counts = Counter(s)
    return -sum(c / len(s) * math.log2(c / len(s)) for c in counts.values())


def _looks_random(token: str) -> bool:
    classes = sum([any(c.islower() for c in token), any(c.isupper() for c in token), any(c.isdigit() for c in token)])
    return classes >= 3 and _entropy(token) >= _ENTROPY_THRESHOLD


@dataclass
class RedactionResult:
    text: str
    count: int


def redact(text: str, known_secrets: Iterable[str] = ()) -> RedactionResult:
    count = 0

    for secret in known_secrets:
        if secret and len(secret) >= 6 and secret in text:
            count += text.count(secret)
            text = text.replace(secret, MASK)

    for rule in RULES:

        def _sub(m: re.Match[str], rule: _Rule = rule) -> str:
            nonlocal count
            value = m.group(rule.group)
            if not value or MASK in value or set(value) <= {"*"} or value.lower() in _NOT_SECRETS:
                return m.group(0)  # already masked (GitHub masks secrets as ***)
            count += 1
            if rule.group == 0:
                return MASK
            start, end = m.span(rule.group)
            base = m.start(0)
            whole = m.group(0)
            return whole[: start - base] + MASK + whole[end - base :]

        text = rule.pattern.sub(_sub, text)

    def _entropy_sub(m: re.Match[str]) -> str:
        nonlocal count
        token = m.group(0)
        if _looks_random(token):
            count += 1
            return MASK
        return token

    text = _TOKEN_RE.sub(_entropy_sub, text)
    return RedactionResult(text=text, count=count)
