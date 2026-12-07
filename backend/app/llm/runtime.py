"""The LLM interface the agent uses, plus the production implementation.

Nodes call `structured(...)` (answer as a Pydantic object) and `tool_step(...)` (one step of a
tool-calling loop). Keeping this interface tiny means tests can script an LLM without any network.

The production runtime adds what the free tier needs:
- a requests-per-minute limiter shared by all workers through Redis,
- a cache for identical structured calls,
- token accounting per incident,
- retries with back-off on 429 / 5xx / timeouts, and clear errors when the quota is used up.
"""

import contextlib
import hashlib
import json
import random
import time
from collections.abc import Callable, Sequence
from typing import Any, Protocol, TypeVar

import redis
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.tools import BaseTool
from pydantic import BaseModel

from app.config import get_settings
from app.errors import (
    LLMQuotaExceededError,
    LLMUnavailableError,
    is_quota_exhausted,
    is_transient_llm_error,
    retry_after_seconds,
)
from app.llm import ModelTier, get_chat_model
from app.log import get_logger

T = TypeVar("T", bound=BaseModel)
log = get_logger(__name__)


def with_retries[R](call: Callable[[], R], what: str, sleep: Callable[[float], None] = time.sleep) -> R:
    """Run an LLM call, retrying transient failures with exponential back-off (capped at 60 s per wait)."""
    retries = get_settings().llm_max_retries
    for attempt in range(retries + 1):
        try:
            return call()
        except Exception as exc:
            if is_quota_exhausted(exc):
                raise LLMQuotaExceededError(str(exc)[:500]) from exc
            if not is_transient_llm_error(exc):
                raise
            if attempt == retries:
                raise LLMUnavailableError(f"{type(exc).__name__} after {retries + 1} attempts: {exc}"[:500]) from exc
            jitter = random.uniform(0, 1)  # noqa: S311 (back-off jitter, not security)
            wait = min(retry_after_seconds(exc) or 2 ** (attempt + 1) + jitter, 60.0)
            log.warning("llm.retry", call=what, attempt=attempt + 1, wait_seconds=round(wait, 1), error=str(exc)[:200])
            sleep(wait)
    raise AssertionError("unreachable")


class AgentLLM(Protocol):
    tokens_used: int
    model_names: set[str]

    def structured(self, schema: type[T], messages: Sequence[BaseMessage], tier: ModelTier = "fast") -> T: ...

    def tool_step(
        self, messages: Sequence[BaseMessage], tools: Sequence[BaseTool], tier: ModelTier = "fast"
    ) -> AIMessage: ...


def _usage_tokens(message: Any) -> int:
    usage = getattr(message, "usage_metadata", None) or {}
    return int(usage.get("total_tokens", 0))


def _model_name(tier: ModelTier) -> str:
    s = get_settings()
    return s.gemini_model_fast if tier == "fast" else s.gemini_model_smart


class RateLimiter:
    """Fixed one-minute windows per model, counted in Redis so every worker shares the budget."""

    def __init__(self, rpm: int):
        self.rpm = rpm
        self._redis: redis.Redis | None = redis.Redis.from_url(get_settings().redis_url, socket_connect_timeout=2)
        self._local: dict[str, int] = {}

    def acquire(self, model: str) -> None:
        if self.rpm <= 0:
            return
        while True:
            window = int(time.time() // 60)
            count = self._count(model, window)
            if count <= self.rpm:
                return
            wait = 60 - (time.time() % 60) + 0.5
            log.info("llm.rate_limited", model=model, wait_seconds=round(wait, 1))
            time.sleep(wait)

    def _count(self, model: str, window: int) -> int:
        key = f"llm:rpm:{model}:{window}"
        if self._redis is not None:
            try:
                count = int(self._redis.incr(key))  # type: ignore[arg-type]
                if count == 1:
                    self._redis.expire(key, 120)
                return count
            except redis.RedisError:
                self._redis = None  # no Redis (e.g. local eval runs): fall back to this process only
        self._local[key] = self._local.get(key, 0) + 1
        return self._local[key]


class LangChainRuntime:
    def __init__(self) -> None:
        s = get_settings()
        self.tokens_used = 0
        self.model_names: set[str] = set()
        self._limiter = RateLimiter(s.gemini_rpm)
        self._cache_ttl = s.llm_cache_ttl_seconds
        try:
            self._cache: redis.Redis | None = redis.Redis.from_url(s.redis_url, socket_connect_timeout=2)
            self._cache.ping()
        except redis.RedisError:
            self._cache = None

    def _cache_key(self, model: str, schema: type[BaseModel], messages: Sequence[BaseMessage]) -> str:
        payload = json.dumps(
            [model, schema.__name__, schema.model_json_schema(), [(m.type, m.content) for m in messages]],
            sort_keys=True,
            default=str,
        )
        return "llm:cache:" + hashlib.sha256(payload.encode()).hexdigest()

    def structured(self, schema: type[T], messages: Sequence[BaseMessage], tier: ModelTier = "fast") -> T:
        model = _model_name(tier)
        self.model_names.add(model)
        key = self._cache_key(model, schema, messages)
        if self._cache is not None and self._cache_ttl > 0:
            try:
                if hit := self._cache.get(key):
                    log.info("llm.cache_hit", schema=schema.__name__)
                    return schema.model_validate_json(hit)  # type: ignore[arg-type]
            except redis.RedisError:
                pass

        runnable = get_chat_model(tier).with_structured_output(schema, include_raw=True)

        def call() -> Any:
            self._limiter.acquire(model)
            return runnable.invoke(list(messages))

        out: Any = with_retries(call, schema.__name__)
        self.tokens_used += _usage_tokens(out.get("raw"))
        parsed = out.get("parsed")
        if parsed is None:
            raise ValueError(f"Model returned no valid {schema.__name__}: {out.get('parsing_error')}")
        result = parsed if isinstance(parsed, schema) else schema.model_validate(parsed)

        if self._cache is not None and self._cache_ttl > 0:
            with contextlib.suppress(redis.RedisError):
                self._cache.setex(key, self._cache_ttl, result.model_dump_json())
        return result

    def tool_step(
        self, messages: Sequence[BaseMessage], tools: Sequence[BaseTool], tier: ModelTier = "fast"
    ) -> AIMessage:
        model = _model_name(tier)
        self.model_names.add(model)
        bound = get_chat_model(tier).bind_tools(list(tools))

        def call() -> Any:
            self._limiter.acquire(model)
            return bound.invoke(list(messages))

        reply = with_retries(call, "tool_step")
        self.tokens_used += _usage_tokens(reply)
        assert isinstance(reply, AIMessage)
        return reply
