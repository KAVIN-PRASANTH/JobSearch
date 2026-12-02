"""Deduplicated async task queue for scheduled job collection work."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Awaitable, Callable, TypeVar


T = TypeVar("T")


@dataclass(order=True)
class QueuedTask:
    """Task wrapper ordered by priority (lower integer = higher priority)."""

    priority: int
    seq: int
    key: str = field(compare=False)
    coro_factory: Callable[[], Awaitable[object]] = field(compare=False)


class AsyncTaskQueue:
    """Manages pending collection jobs while avoiding duplicate concurrent enqueues."""

    def __init__(self) -> None:
        self._queue: asyncio.PriorityQueue[QueuedTask] = asyncio.PriorityQueue()
        self._inflight_keys: set[str] = set()
        self._seq = 0
        self._lock = asyncio.Lock()

    async def put(
        self,
        key: str,
        coro_factory: Callable[[], Awaitable[object]],
        *,
        priority: int = 10,
    ) -> bool:
        """Enqueue a task if its key is not already queued or running."""
        async with self._lock:
            if key in self._inflight_keys:
                return False
            self._seq += 1
            self._inflight_keys.add(key)
            await self._queue.put(
                QueuedTask(
                    priority=priority,
                    seq=self._seq,
                    key=key,
                    coro_factory=coro_factory,
                )
            )
            return True

    async def get(self) -> QueuedTask:
        return await self._queue.get()

    async def mark_done(self, key: str) -> None:
        async with self._lock:
            self._inflight_keys.discard(key)
        self._queue.task_done()

    def qsize(self) -> int:
        return self._queue.qsize()

