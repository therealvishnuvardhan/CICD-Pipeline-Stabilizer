"""GitHub credentials: a GitHub App installation token when configured, else a personal access token.

With neither, requests go out unauthenticated (public repos only, 60 requests/hour).
"""

import threading
import time
from pathlib import Path

import httpx
import jwt

from app.config import get_settings

_cache: dict[int, tuple[str, float]] = {}  # installation id -> (token, expires_at)
_lock = threading.Lock()


def app_configured() -> bool:
    s = get_settings()
    return bool(s.github_app_id and s.github_app_private_key_path)


def _app_jwt() -> str:
    s = get_settings()
    key = Path(s.github_app_private_key_path or "").read_text()
    now = int(time.time())
    return jwt.encode({"iat": now - 60, "exp": now + 540, "iss": s.github_app_id}, key, algorithm="RS256")


def _installation_token(installation_id: int) -> str:
    with _lock:
        cached = _cache.get(installation_id)
        if cached and cached[1] - time.time() > 120:
            return cached[0]
        res = httpx.post(
            f"{get_settings().github_api_url}/app/installations/{installation_id}/access_tokens",
            headers={"Authorization": f"Bearer {_app_jwt()}", "Accept": "application/vnd.github+json"},
            timeout=20,
        )
        res.raise_for_status()
        token = res.json()["token"]
        _cache[installation_id] = (token, time.time() + 3600)
        return token


def get_token(installation_id: int | None = None) -> str | None:
    if installation_id and app_configured():
        return _installation_token(installation_id)
    pat = get_settings().github_token
    return pat.get_secret_value() if pat else None
