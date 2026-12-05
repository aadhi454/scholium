"""Real-time job progress event bus (Redis Pub/Sub primary; in-memory asyncio fallback)."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from collections.abc import AsyncIterator
from typing import Any

import redis.asyncio as aioredis

from scholium_api.config import get_settings


class InMemoryEventBus:
    """Per-process pub/sub for SSE job progress in zero-infra dev/tests."""

    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)

    async def publish(self, job_id: str, event: dict[str, Any]) -> None:
        for queue in list(self._subscribers.get(job_id, ())):
            await queue.put(event)

    async def subscribe(self, job_id: str) -> AsyncIterator[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._subscribers[job_id].add(queue)
        try:
            while True:
                event = await queue.get()
                yield event
                if event.get("status") in {"completed", "failed"}:
                    break
        finally:
            self._subscribers[job_id].discard(queue)


class RedisEventBus:
    """Distributed Redis Pub/Sub event bus for multi-worker deployments."""

    def __init__(self, redis_url: str) -> None:
        self.redis_url = redis_url

    async def publish(self, job_id: str, event: dict[str, Any]) -> None:
        client = aioredis.from_url(self.redis_url)
        try:
            await client.publish(f"scholium:job:{job_id}", json.dumps(event))
        finally:
            await client.aclose()

    async def subscribe(self, job_id: str) -> AsyncIterator[dict[str, Any]]:
        client = aioredis.from_url(self.redis_url)
        pubsub = client.pubsub()
        channel = f"scholium:job:{job_id}"
        await pubsub.subscribe(channel)
        try:
            async for message in pubsub.listen():
                if message.get("type") != "message":
                    continue
                payload = json.loads(message["data"])
                yield payload
                if payload.get("status") in {"completed", "failed"}:
                    break
        finally:
            await pubsub.unsubscribe(channel)
            await pubsub.aclose()
            await client.aclose()


_in_memory_bus = InMemoryEventBus()


def get_event_bus() -> InMemoryEventBus | RedisEventBus:
    settings = get_settings()
    if settings.queue_backend == "redis" and settings.redis_url:
        return RedisEventBus(settings.redis_url)
    return _in_memory_bus
