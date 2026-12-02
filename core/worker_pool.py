"""Async worker pool draining tasks from AsyncTaskQueue."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from core.task_queue import AsyncTaskQueue


logger = logging.getLogger("job_hunter.worker_pool")


class AsyncWorkerPool:
    """Runs N async workers consuming collection jobs cleanly."""

    def __init__(self, queue: AsyncTaskQueue, *, num_workers: int = 10) -> None:
        self.queue = queue
        self.num_workers = max(1, num_workers)
        self._workers: list[asyncio.Task[Any]] = []
        self._running = False

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._workers = [
            asyncio.create_task(self._worker_loop(idx), name=f"worker-{idx}")
            for idx in range(1, self.num_workers + 1)
        ]

    async def stop(self) -> None:
        self._running = False
        for task in self._workers:
            task.cancel()
        if self._workers:
            await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers.clear()

    async def _worker_loop(self, worker_id: int) -> None:
        while self._running:
            try:
                item = await self.queue.get()
            except asyncio.CancelledError:
                break

            try:
                await item.coro_factory()
            except asyncio.CancelledError:
                await self.queue.mark_done(item.key)
                break
            except Exception as exc:
                logger.warning(
                    "Worker-%d failed task %s: %s", worker_id, item.key, exc
                )
            else:
                await self.queue.mark_done(item.key)
                continue

            await self.queue.mark_done(item.key)

