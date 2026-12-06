"""UI authentication.

Off by default (no OAuth app configured): the UI is open and actions are attributed to LOCAL_ACTOR.
On when GITHUB_OAUTH_CLIENT_ID/SECRET are set: users sign in with GitHub, only logins listed in
ALLOWED_GITHUB_USERS get a session, and every state-changing endpoint requires one.

Sessions are a signed cookie (HMAC-SHA256), so the server keeps no session table.
"""

import base64
import hashlib
import hmac
import json
import time
from typing import Any

from fastapi import HTTPException, Request, status

from app.config import get_settings

COOKIE = "stabilizer_session"
SESSION_SECONDS = 7 * 24 * 3600


def auth_enabled() -> bool:
    s = get_settings()
    return bool(s.github_oauth_client_id and s.github_oauth_client_secret)


def _secret() -> bytes:
    s = get_settings()
    if s.session_secret is None or len(s.session_secret.get_secret_value()) < 16:
        raise RuntimeError("SESSION_SECRET (16+ characters) is required when GitHub sign-in is enabled")
    return s.session_secret.get_secret_value().encode()


def sign(payload: dict[str, Any]) -> str:
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")
    mac = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{mac}"


def unsign(token: str | None) -> dict[str, Any] | None:
    if not token or "." not in token:
        return None
    body, mac = token.rsplit(".", 1)
    if not hmac.compare_digest(mac, hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()):
        return None
    try:
        payload: dict[str, Any] = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except ValueError:
        return None
    if payload.get("exp", 0) < time.time():
        return None
    return payload


def session_user(request: Request) -> str | None:
    if not auth_enabled():
        return get_settings().local_actor
    payload = unsign(request.cookies.get(COOKIE))
    login = payload.get("login") if payload else None
    allowed = {u.lower() for u in get_settings().allowed_github_users}
    return login if login and login.lower() in allowed else None


def current_actor(request: Request) -> str:
    """FastAPI dependency for state-changing endpoints: who is acting (401 if sign-in is required)."""
    actor = session_user(request)
    if actor is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in with GitHub to do this")
    return actor
