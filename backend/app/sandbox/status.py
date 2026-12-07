"""Whether the worker can run sandboxes. The worker writes it to Redis; the API reads it."""

import contextlib

import redis

from app.config import get_settings

KEY = "stabilizer:sandbox_available"


def record_sandbox_status(available: bool) -> None:
    with contextlib.suppress(redis.RedisError):
        redis.Redis.from_url(get_settings().redis_url).set(KEY, "1" if available else "0", ex=3600)


def sandbox_status() -> bool | None:
    """True / False as last reported by a worker; None when no worker has reported recently."""
    try:
        value = redis.Redis.from_url(get_settings().redis_url, socket_connect_timeout=1).get(KEY)
    except redis.RedisError:
        return None
    return None if value is None else value == b"1"
