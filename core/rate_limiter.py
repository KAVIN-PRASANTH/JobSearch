"""Async domain-aware rate limiting and concurrency control."""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict


class DomainRateLimiter:
    """Coordinates global concurrency and per-domain pacing/backoff."""

    def __init__(
        self,
        requests_per_second_per_domain: float = 2.0,
        max_concurrent_requests: int = 15,
    ) -> None:
        self.min_interval = (
            1.0 / requests_per_second_per_domain
            if requests_per_second_per_domain > 0
            else 0.0
        )
        self.semaphore = asyncio.Semaphore(max(1, max_concurrent_requests))
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._next_allowed_at: dict[str, float] = defaultdict(float)

    async def acquire(self, domain_key: str) -> None:
        """Wait until the domain is eligible for the next request."""
        async with self._locks[domain_key]:
            now = time.monotonic()
            wait_seconds = self._next_allowed_at[domain_key] - now
            if wait_seconds > 0:
                await asyncio.sleep(wait_seconds)
                now = time.monotonic()
            self._next_allowed_at[domain_key] = now + self.min_interval

    async def penalize(self, domain_key: str, delay_seconds: float) -> None:
        """Push back the next allowed request time after HTTP 429 or throttling."""
        if delay_seconds <= 0:
            return
        async with self._locks[domain_key]:
            target = time.monotonic() + delay_seconds
            if target > self._next_allowed_at[domain_key]:
                self._next_allowed_at[domain_key] = target

