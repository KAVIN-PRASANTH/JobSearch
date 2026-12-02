"""Himalayas public remote jobs JSON API collector."""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from collectors.aggregators._feed_utils import strip_html
from collectors.base import CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import fetch_json_with_retry
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.himalayas")


class HimalayasCollector:
    """Collects remote tech roles from Himalayas public JSON API."""

    source_name = "himalayas"
    API_URL = "https://himalayas.app/jobs/api"

    async def collect(
        self,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None = None,
        *,
        limit: int = 50,
        pages: int = 2,
    ) -> CollectionOutcome:
        started = time.monotonic()
        http_requests = 0
        try:
            jobs: list[RawJob] = []
            seen_ids: set[str] = set()
            for page in range(max(1, pages)):
                http_requests += 1
                payload = await fetch_json_with_retry(
                    client,
                    self.API_URL,
                    rate_limiter=rate_limiter,
                    params={"limit": limit, "offset": page * limit},
                )
                batch = self._parse_payload(payload)
                for job in batch:
                    if job.external_id not in seen_ids:
                        seen_ids.add(job.external_id)
                        jobs.append(job)
                raw_count = len(payload.get("jobs") or []) if isinstance(payload, dict) else 0
                if raw_count < limit:
                    break
            return CollectionOutcome(
                source_key="aggregator:himalayas",
                source_name=self.source_name,
                target_name="Himalayas",
                jobs=jobs,
                http_requests=http_requests,
                duration_seconds=round(time.monotonic() - started, 3),
            )
        except Exception as exc:
            logger.warning("Himalayas collection failed: %s", exc)
            return CollectionOutcome(
                source_key="aggregator:himalayas",
                source_name=self.source_name,
                target_name="Himalayas",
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
            title = str(item.get("title") or "").strip()
            company = str(item.get("companyName") or "").strip()
            job_url = str(
                item.get("applicationLink") or item.get("guid") or ""
            ).strip()
            ext_id = str(item.get("guid") or job_url).strip()
            if not title or not company or not job_url:
                continue

            locs = item.get("locationRestrictions") or []
            if isinstance(locs, list) and locs:
                location = ", ".join(str(x).strip() for x in locs if str(x).strip())
            else:
                location = "Anywhere / Remote"

            salary = None
            if item.get("minSalary") or item.get("maxSalary"):
                salary = {
                    "min": item.get("minSalary"),
                    "max": item.get("maxSalary"),
                    "currency": item.get("currency") or "USD",
                    "interval": "yearly",
                }

            emp_type = item.get("employmentType")
            jobs.append(
                RawJob(
                    external_id=ext_id,
                    title=title,
                    company=company,
                    location=location,
                    work_mode="Remote",
                    employment_type=str(emp_type) if emp_type else None,
                    description=strip_html(
                        str(item.get("description") or item.get("excerpt") or "")
                    ),
                    salary=salary,
                    source=self.source_name,
                    job_url=job_url,
                    apply_url=str(item.get("applicationLink") or job_url).strip(),
                    posted_at=item.get("pubDate"),
                    is_official_source=False,
                )
            )
        return jobs

