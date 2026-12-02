"""Core runtime utilities: logging, rate limiting, retries, queue, worker pool & engine."""

from typing import TYPE_CHECKING

from core.logging_setup import setup_logging
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import RetryableHTTPError, fetch_json_with_retry
from core.task_queue import AsyncTaskQueue
from core.worker_pool import AsyncWorkerPool

if TYPE_CHECKING:
    from core.engine import JobHunterEngine, load_companies, load_preferences, load_sources
    from core.scheduler import JobHunterScheduler

__all__ = [
    "AsyncTaskQueue",
    "AsyncWorkerPool",
    "DomainRateLimiter",
    "JobHunterEngine",
    "JobHunterScheduler",
    "RetryableHTTPError",
    "fetch_json_with_retry",
    "load_companies",
    "load_preferences",
    "load_sources",
    "setup_logging",
]


def __getattr__(name: str):
    if name in {"JobHunterEngine", "load_companies", "load_preferences", "load_sources"}:
        from core import engine

        return getattr(engine, name)
    if name == "JobHunterScheduler":
        from core.scheduler import JobHunterScheduler

        return JobHunterScheduler
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
