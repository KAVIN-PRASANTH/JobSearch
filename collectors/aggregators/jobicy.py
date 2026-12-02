"""Jobicy public remote jobs JSON API collector."""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from collectors.base import CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import fetch_json_with_retry
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.jobicy")


class JobicyCollector:
    """Collects jobs from Jobicy public v2 remote jobs endpoint."""

    source_name = "jobicy"
    API_URL = "https://jobicy.com/api/v2/remote-jobs"

    async def collect(
        self,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None = None,
        *,
        count: int = 50,
        queries: tuple[dict[str, Any], ...] = (
            {},
            {"geo": "apac"},
            {"tag": "python"},
        ),
    ) -> CollectionOutcome:
        started = time.monotonic()
        http_requests = 0
        try:
            jobs: list[RawJob] = []
            seen_ids: set[str] = set()
            for extra in queries:
                http_requests += 1
                params = {"count": count, **extra}
                payload = await fetch_json_with_retry(
                    client,
                    self.API_URL,
                    rate_limiter=rate_limiter,
                    params=params,
                )
                for job in self._parse_payload(payload):
                    if job.external_id not in seen_ids:
                        seen_ids.add(job.external_id)
                        jobs.append(job)
            return CollectionOutcome(
                source_key="aggregator:jobicy",
                source_name=self.source_name,
                target_name="Jobicy",
                jobs=jobs,
                http_requests=http_requests,
                duration_seconds=round(time.monotonic() - started, 3),
            )
        except Exception as exc:
            logger.warning("Jobicy collection failed: %s", exc)
            return CollectionOutcome(
                source_key="aggregator:jobicy",
                source_name=self.source_name,
                target_name="Jobicy",
                error=str(exc),
                http_requests=max(1, http_requests),
                duration_seconds=round(time.monotonic() - started, 3),
            )

    def _parse_payload(self, payload: Any) -> list[RawJob]:
        if not isinstance(payload, dict):
            return []
        jobs: list[RawJob] = []
        for item in payload.get("jobs") or []:
            if not isinstance(item, dict):
                continue
            ext_id = str(item.get("id") or "")
            title = str(item.get("jobTitle") or "").strip()
            company = str(item.get("companyName") or "").strip()
            job_url = str(item.get("url") or "").strip()
            if not ext_id or not title or not company or not job_url:
                continue

            salary = None
            if item.get("annualSalaryMin") or item.get("annualSalaryMax"):
                salary = {
                    "min": item.get("annualSalaryMin"),
                    "max": item.get("annualSalaryMax"),
                    "currency": item.get("salaryCurrency"),
                    "interval": "yearly",
                }

            jobs.append(
                RawJob(
                    external_id=ext_id,
                    title=title,
                    company=company,
                    location=item.get("jobGeo") or "Remote",
                    work_mode="Remote",
                    employment_type=(
                        ", ".join(item["jobType"])
                        if isinstance(item.get("jobType"), list)
                        else item.get("jobType")
                    ),
                    description=str(item.get("jobDescription") or item.get("jobExcerpt") or ""),
                    salary=salary,
                    source=self.source_name,
                    job_url=job_url,
                    apply_url=job_url,
                    posted_at=item.get("pubDate"),
                    is_official_source=False,
                )
            )
        return jobs

