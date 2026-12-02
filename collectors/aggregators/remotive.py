"""Remotive public remote jobs API collector."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from collectors.base import CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import fetch_json_with_retry
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.remotive")


class RemotiveCollector:
    """Collects jobs from Remotive public API."""

    source_name = "remotive"
    API_URL = "https://remotive.com/api/remote-jobs"

    async def collect(
        self,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None = None,
        *,
        category: str = "software-dev",
        limit: int = 50,
    ) -> CollectionOutcome:
        try:
            payload = await fetch_json_with_retry(
                client,
                self.API_URL,
                rate_limiter=rate_limiter,
                params={"category": category, "limit": limit},
            )
            jobs = self._parse_payload(payload)
            return CollectionOutcome(
                source_key="aggregator:remotive",
                source_name=self.source_name,
                target_name="Remotive",
                jobs=jobs,
            )
        except Exception as exc:
            logger.warning("Remotive collection failed: %s", exc)
            return CollectionOutcome(
                source_key="aggregator:remotive",
                source_name=self.source_name,
                target_name="Remotive",
                error=str(exc),
            )

    def _parse_payload(self, payload: Any) -> list[RawJob]:
        if not isinstance(payload, dict):
            return []
        jobs: list[RawJob] = []
        for item in payload.get("jobs") or []:
            if not isinstance(item, dict):
                continue
            ext_id = str(item.get("id") or "")
            title = str(item.get("title") or "").strip()
            company = str(item.get("company_name") or "").strip()
            job_url = str(item.get("url") or "").strip()
            if not ext_id or not title or not company or not job_url:
                continue

            jobs.append(
                RawJob(
                    external_id=ext_id,
                    title=title,
                    company=company,
                    location=item.get("candidate_required_location") or "Remote",
                    work_mode="Remote",
                    employment_type=item.get("job_type"),
                    description=str(item.get("description") or ""),
                    skills=[str(t) for t in (item.get("tags") or []) if t],
                    salary=item.get("salary") or None,
                    source=self.source_name,
                    job_url=job_url,
                    apply_url=job_url,
                    posted_at=item.get("publication_date"),
                    is_official_source=False,
                )
            )
        return jobs

