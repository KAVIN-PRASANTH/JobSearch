"""RemoteOK public JSON feed collector."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from collectors.base import CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import fetch_json_with_retry
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.remoteok")


class RemoteOKCollector:
    """Collects remote jobs from RemoteOK public JSON API."""

    source_name = "remoteok"
    API_URL = "https://remoteok.com/api"

    async def collect(
        self,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None = None,
    ) -> CollectionOutcome:
        try:
            payload = await fetch_json_with_retry(
                client,
                self.API_URL,
                rate_limiter=rate_limiter,
                headers={"Accept": "application/json"},
            )
            jobs = self._parse_payload(payload)
            return CollectionOutcome(
                source_key="aggregator:remoteok",
                source_name=self.source_name,
                target_name="RemoteOK",
                jobs=jobs,
            )
        except Exception as exc:
            logger.warning("RemoteOK collection failed: %s", exc)
            return CollectionOutcome(
                source_key="aggregator:remoteok",
                source_name=self.source_name,
                target_name="RemoteOK",
                error=str(exc),
            )

    def _parse_payload(self, payload: Any) -> list[RawJob]:
        if not isinstance(payload, list):
            return []
        jobs: list[RawJob] = []
        for item in payload:
            if not isinstance(item, dict) or not item.get("position"):
                continue
            ext_id = str(item.get("id") or item.get("slug") or "")
            title = str(item.get("position") or "").strip()
            company = str(item.get("company") or "").strip()
            job_url = str(item.get("url") or "").strip()
            if not ext_id or not title or not company or not job_url:
                continue

            salary = None
            if item.get("salary_min") or item.get("salary_max"):
                salary = {
                    "min": item.get("salary_min"),
                    "max": item.get("salary_max"),
                    "currency": "USD",
                    "interval": "yearly",
                }

            jobs.append(
                RawJob(
                    external_id=ext_id,
                    title=title,
                    company=company,
                    location=item.get("location") or "Remote",
                    work_mode="Remote",
                    employment_type="Full-time",
                    description=str(item.get("description") or ""),
                    skills=[str(t) for t in (item.get("tags") or []) if t],
                    salary=salary,
                    source=self.source_name,
                    job_url=job_url,
                    apply_url=str(item.get("apply_url") or job_url),
                    posted_at=item.get("date"),
                    is_official_source=False,
                )
            )
        return jobs

