"""Base collector interfaces and shared result contracts."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import httpx

from core.rate_limiter import DomainRateLimiter
from models.company import CompanyConfig
from models.job import RawJob


@dataclass
class CollectionOutcome:
    """Result returned by a single collector execution with telemetry."""

    source_key: str
    source_name: str
    target_name: str
    jobs: list[RawJob] = field(default_factory=list)
    error: str | None = None
    http_requests: int = 1
    duration_seconds: float = 0.0
    query_stats: list[dict[str, Any]] = field(default_factory=list)
    not_modified: bool = False
    etag: str | None = None
    last_modified: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


class BaseCollector(ABC):
    """Abstract base class for company ATS and portal collectors."""

    source_name: str = "base"

    @abstractmethod
    async def collect(
        self,
        company: CompanyConfig,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None = None,
    ) -> CollectionOutcome:
        """Collect raw job listings for a given company configuration."""
