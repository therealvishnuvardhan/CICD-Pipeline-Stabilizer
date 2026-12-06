"""Optional chat notifications (Slack or Discord incoming webhooks). Never raises."""

import httpx

from app.config import get_settings
from app.log import get_logger

log = get_logger(__name__)


def notify(text: str, link_path: str | None = None) -> None:
    settings = get_settings()
    if settings.notify_webhook_url is None or not settings.notify_webhook_url.get_secret_value():
        return
    url = settings.notify_webhook_url.get_secret_value()
    if link_path:
        text = f"{text}\n{settings.frontend_url.rstrip('/')}{link_path}"
    body = {"content": text} if "discord.com" in url else {"text": text}
    try:
        httpx.post(url, json=body, timeout=10).raise_for_status()
    except httpx.HTTPError as exc:
        log.warning("notify.failed", error=str(exc))
