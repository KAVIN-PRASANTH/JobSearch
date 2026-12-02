"""Jooble API collector (requires JOOBLE_API_KEY)."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlparse

import httpx

from collectors.base import CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.jooble")


class JoobleCollector:
    """Collects jobs from Jooble REST API when JOOBLE_API_KEY is configured."""

    source_name = "jooble"
    API_URL = "https://jooble.org/api/{api_key}"

    def __init__(self, api_key: str | None) -> None:
        self.api_key = (api_key or "").strip()

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    async def collect(
        self,
        client: httpx.AsyncClient,
        *,
        queries: list[str],
        location: str = "Bengaluru",
        rate_limiter: DomainRateLimiter | None = None,
    ) -> CollectionOutcome | None:
        if not self.is_configured:
            logger.debug("Jooble API key not configured; skipping.")
            return None

        url = self.API_URL.format(api_key=self.api_key)
        domain = urlparse(url).netloc
        collected: list[RawJob] = []
        errors: list[str] = []

        for query in queries:
            try:
                if rate_limiter is not None:
                    await rate_limiter.acquire(domain)
                resp = await client.post(
                    url,
                    json={"keywords": query, "location": location},
                )
                resp.raise_for_status()
                collected.extend(self._parse_payload(resp.json()))
            except Exception as exc:
                errors.append(f"{query}: {exc}")

        if not collected and errors:
            return CollectionOutcome(
                source_key="aggregator:jooble",
                source_name=self.source_name,
                target_name="Jooble",
                error="; ".join(errors[:3]),
            )

        return CollectionOutcome(
            source_key="aggregator:jooble",
            source_name=self.source_name,
            target_name="Jooble",
            jobs=collected,
        )

    def _parse_payload(self, payload: Any) -> list[RawJob]:
        if not isinstance(payload, dict):
            return []
        jobs: list[RawJob] = []
        for item in payload.get("jobs") or []:
            if not isinstance(item, dict):
                continue
            ext_id = str(item.get("id") or item.get("link") or "")
            title = str(item.get("title") or "").strip()
            company = str(item.get("company") or "").strip()
            job_url = str(item.get("link") or "").strip()
            if not ext_id or not title or not company or not job_url:
                continue

            jobs.append(
                RawJob(
                    external_id=ext_id,
                    title=title,
                    company=company,
                    location=item.get("location"),
                    employment_type=item.get("type"),
                    description=str(item.get("snippet") or ""),
                    salary=item.get("salary") or None,
                    source=self.source_name,
                    job_url=job_url,
                    apply_url=job_url,
                    posted_at=item.get("updated"),
                    is_official_source=False,
                )
            )
        return jobs

