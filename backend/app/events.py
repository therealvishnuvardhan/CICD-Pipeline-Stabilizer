"""Live events for the UI: workers publish to a Redis channel, the API relays it over WebSocket."""

import json
from functools import lru_cache
from typing import Any

import redis

from app.config import get_settings
from app.log import get_logger

CHANNEL = "stabilizer:events"
log = get_logger(__name__)


@lru_cache
def _client() -> redis.Redis:
    return redis.Redis.from_url(get_settings().redis_url, socket_connect_timeout=2)


def publish(event_type: str, **data: Any) -> None:
    """Best effort: a missing Redis must never break ingestion or the agent."""
    try:
        _client().publish(CHANNEL, json.dumps({"type": event_type, **data}, default=str))
    except redis.RedisError as exc:
        log.warning("events.publish_failed", event_type=event_type, error=str(exc))
