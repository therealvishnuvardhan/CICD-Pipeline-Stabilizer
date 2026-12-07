"""Turn exceptions into reasons a person can act on (shown on the incident when an analysis fails)."""

import re

from pydantic import ValidationError


class LLMQuotaExceededError(RuntimeError):
    """The model provider's quota is used up (e.g. the free tier's daily limit). Retrying soon won't help."""


class LLMUnavailableError(RuntimeError):
    """The model provider kept failing (429 / 5xx / timeouts) after all retries."""


def _status_of(exc: BaseException) -> int | None:
    status = getattr(exc, "status", None) or getattr(exc, "status_code", None) or getattr(exc, "code", None)
    return status if isinstance(status, int) else None


def describe_failure(exc: BaseException) -> tuple[str, str]:
    """(code, message) for an analysis that stopped with `exc`."""
    from app.providers.github.client import GitHubError

    name = type(exc).__name__
    detail = str(exc).strip()
    if name in {"SoftTimeLimitExceeded", "TimeLimitExceeded"}:
        return "timeout", "The analysis took too long and was stopped. Try again, or raise ANALYSIS_TIME_LIMIT_SECONDS."
    if isinstance(exc, LLMQuotaExceededError):
        return (
            "llm_quota",
            f"The Gemini quota is used up: {detail[:300]}. Try again after it resets, or use a paid key.",
        )
    if isinstance(exc, LLMUnavailableError):
        return "llm_unavailable", f"Gemini is unavailable right now ({detail[:300]}). Try again in a few minutes."
    if isinstance(exc, GitHubError):
        status = exc.status
        if status == 401:
            return "github_auth", "GitHub rejected the token (401). Check GITHUB_TOKEN or the GitHub App credentials."
        if status == 403:
            return "github_forbidden", f"GitHub refused access (403): {detail[:300]}. Check the token's permissions."
        if status == 404:
            return "github_not_found", f"GitHub could not find something the analysis needed (404): {detail[:300]}"
        if status >= 500:
            return "github_unavailable", f"GitHub had a server error ({status}). Try again later."
        return "github_error", detail[:400]
    if isinstance(exc, ValidationError):
        return "llm_bad_output", "The model returned an answer in the wrong format. Re-analyse to try again."
    if name == "LLMNotConfiguredError":
        return "llm_not_configured", detail
    if re.search(r"connect|timed? ?out|network", detail, re.IGNORECASE) or name in {"ConnectError", "ReadTimeout"}:
        return "network", f"A network error interrupted the analysis: {detail[:300]}"
    return "internal", f"{name}: {detail}"[:800]


def is_transient_llm_error(exc: BaseException) -> bool:
    """429 / 5xx / timeouts: worth retrying with back-off."""
    status = _status_of(exc)
    if status in {429, 500, 502, 503, 504}:
        return True
    text = f"{type(exc).__name__} {exc}"
    return bool(
        re.search(
            r"\b(429|500|502|503|504)\b|RESOURCE_EXHAUSTED|ResourceExhausted|UNAVAILABLE|ServiceUnavailable|"
            r"InternalServerError|DEADLINE_EXCEEDED|overloaded|timed? ?out|Timeout|ConnectError|RemoteProtocolError",
            text,
        )
    )


def is_quota_exhausted(exc: BaseException) -> bool:
    """A daily/project quota (not a per-minute rate limit) is used up."""
    text = str(exc)
    return bool(re.search(r"PerDay|per day|daily|quota.*exceeded.*(day|project)|limit: 0\b", text, re.IGNORECASE))


def retry_after_seconds(exc: BaseException) -> float | None:
    """The delay the provider asked for, e.g. "Please retry in 23.4s" or retryDelay: '23s'."""
    m = re.search(r"retry(?:Delay)?['\"]?\s*(?:in|:)\s*['\"]?(\d+(?:\.\d+)?)\s*s", str(exc), re.IGNORECASE)
    return float(m.group(1)) if m else None
