"""Sliding-window rate limiter (Redis-backed in production, in-memory locally)."""

from __future__ import annotations

import time
from collections import defaultdict, deque

import redis.asyncio as aioredis
from fastapi import HTTPException, Request, status

from scholium_api.config import get_settings

_memory_buckets: dict[str, deque[float]] = defaultdict(deque)


def reset_rate_limits() -> None:
    """Clear in-memory rate limit buckets (used in test isolation)."""
    _memory_buckets.clear()


class RateLimiter:
    """FastAPI dependency enforcing per-IP/route request limits."""

    def __init__(self, *, max_requests: int, window_seconds: int, scope: str) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.scope = scope

    async def __call__(self, request: Request) -> None:
        settings = get_settings()
        if settings.app_env == "test":
            return

        client_ip = request.client.host if request.client else "unknown"
        key = f"scholium:rl:{self.scope}:{client_ip}"

        if settings.queue_backend == "redis" and settings.redis_url:
            client = aioredis.from_url(settings.redis_url)
            try:
                count = await client.incr(key)
                if count == 1:
                    await client.expire(key, self.window_seconds)
                if count > self.max_requests:
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail=f"Rate limit exceeded for {self.scope}. Try again shortly.",
                    )
                return
            finally:
                await client.aclose()

        now = time.monotonic()
        bucket = _memory_buckets[key]
        cutoff = now - self.window_seconds
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded for {self.scope}. Try again shortly.",
            )
        bucket.append(now)
