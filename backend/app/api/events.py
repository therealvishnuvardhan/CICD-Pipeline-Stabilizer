"""WebSocket relay of live events (Redis pub/sub -> browser)."""

import asyncio
import contextlib

import redis.asyncio as aioredis
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.config import get_settings
from app.events import CHANNEL
from app.log import get_logger

router = APIRouter()
log = get_logger(__name__)


@router.websocket("/ws/events")
async def events(ws: WebSocket) -> None:
    await ws.accept()
    client = aioredis.Redis.from_url(get_settings().redis_url)
    pubsub = client.pubsub()
    await pubsub.subscribe(CHANNEL)

    async def pump() -> None:
        async for message in pubsub.listen():
            if message.get("type") == "message":
                data = message["data"]
                await ws.send_text(data.decode() if isinstance(data, bytes) else str(data))

    async def drain_client() -> None:  # detects the browser closing the socket
        while True:
            await ws.receive_text()

    tasks = [asyncio.create_task(pump()), asyncio.create_task(drain_client())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except WebSocketDisconnect:
        pass
    finally:
        for t in tasks:
            t.cancel()
        with contextlib.suppress(Exception):
            await pubsub.unsubscribe(CHANNEL)
            await pubsub.aclose()
            await client.aclose()
