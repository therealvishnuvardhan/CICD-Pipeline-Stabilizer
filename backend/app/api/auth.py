"""GitHub OAuth sign-in for the UI (optional; see app/auth.py)."""

import secrets
import time
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import RedirectResponse

from app.auth import COOKIE, SESSION_SECONDS, auth_enabled, session_user, sign, unsign
from app.config import get_settings
from app.log import get_logger

router = APIRouter(prefix="/auth", tags=["auth"])
log = get_logger(__name__)
STATE_COOKIE = "stabilizer_oauth_state"


@router.get("/me")
def me(request: Request) -> dict[str, object]:
    return {"auth_enabled": auth_enabled(), "user": session_user(request)}


@router.get("/login")
def login(request: Request) -> RedirectResponse:
    if not auth_enabled():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "GitHub sign-in is not configured")
    s = get_settings()
    state = secrets.token_urlsafe(24)
    query = urlencode(
        {
            "client_id": s.github_oauth_client_id,
            "redirect_uri": str(request.url_for("callback")),
            "scope": "read:user",
            "state": state,
            "allow_signup": "false",
        }
    )
    res = RedirectResponse(f"https://github.com/login/oauth/authorize?{query}")
    res.set_cookie(STATE_COOKIE, sign({"state": state, "exp": time.time() + 600}), httponly=True, samesite="lax")
    return res


@router.get("/callback", name="callback")
def callback(request: Request, code: str, state: str) -> RedirectResponse:
    s = get_settings()
    saved = unsign(request.cookies.get(STATE_COOKIE))
    if not saved or saved.get("state") != state:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Sign-in expired or was tampered with; try again")
    assert s.github_oauth_client_secret is not None
    token_res = httpx.post(
        "https://github.com/login/oauth/access_token",
        data={
            "client_id": s.github_oauth_client_id,
            "client_secret": s.github_oauth_client_secret.get_secret_value(),
            "code": code,
        },
        headers={"Accept": "application/json"},
        timeout=20,
    )
    access_token = token_res.json().get("access_token")
    if not access_token:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "GitHub did not return an access token")
    user = httpx.get(
        "https://api.github.com/user", headers={"Authorization": f"Bearer {access_token}"}, timeout=20
    ).json()
    login_name = user.get("login")
    allowed = {u.lower() for u in s.allowed_github_users}
    if not login_name or login_name.lower() not in allowed:
        log.warning("auth.denied", login=login_name)
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"{login_name} is not in ALLOWED_GITHUB_USERS")

    res = RedirectResponse(s.frontend_url)
    res.set_cookie(
        COOKIE,
        sign({"login": login_name, "exp": time.time() + SESSION_SECONDS}),
        max_age=SESSION_SECONDS,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
    )
    res.delete_cookie(STATE_COOKIE)
    log.info("auth.signed_in", login=login_name)
    return res


@router.post("/logout")
def logout() -> RedirectResponse:
    res = RedirectResponse(get_settings().frontend_url, status_code=status.HTTP_303_SEE_OTHER)
    res.delete_cookie(COOKIE)
    return res
