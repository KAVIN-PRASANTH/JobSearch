"""Working Nomads public remote jobs JSON API collector."""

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


logger = logging.getLogger("job_hunter.collectors.workingnomads")


class WorkingNomadsCollector:
    """Collects global remote engineering roles from Working Nomads public API."""

    source_name = "workingnomads"
    API_URL = "https://www.workingnomads.com/api/exposed_jobs/"

    async def collect(
        self,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None = None,
        *,
        limit: int = 120,
    ) -> CollectionOutcome:
        started = time.monotonic()
        try:
            payload = await fetch_json_with_retry(
                client,
                self.API_URL,
                rate_limiter=rate_limiter,
            )
            jobs = self._parse_payload(payload, limit=limit)
            return CollectionOutcome(
                source_key="aggregator:workingnomads",
                source_name=self.source_name,
                target_name="WorkingNomads",
                jobs=jobs,
                http_requests=1,
                duration_seconds=round(time.monotonic() - started, 3),
            )
        except Exception as exc:
            logger.warning("WorkingNomads collection failed: %s", exc)
            return CollectionOutcome(
                source_key="aggregator:workingnomads",
                source_name=self.source_name,
                target_name="WorkingNomads",
                error=str(exc),
                duration_seconds=round(time.monotonic() - started, 3),
            )

    def _parse_payload(self, payload: Any, *, limit: int = 120) -> list[RawJob]:
        if not isinstance(payload, list):
            return []

        results: list[RawJob] = []
        seen_urls: set[str] = set()
        for item in payload[: max(1, limit)]:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            job_url = str(item.get("url") or "").strip()
            if not title or not job_url or job_url in seen_urls:
                continue
            seen_urls.add(job_url)

            company = str(item.get("company_name") or "").strip() or "WorkingNomads Employer"
            loc = str(item.get("location") or "").strip() or "Anywhere"
            tags_raw = str(item.get("tags") or "")
            skills = [t.strip() for t in tags_raw.split(",") if t.strip()]
            category = str(item.get("category_name") or "").strip()
            if category and "development" not in category.lower() and not any(
                k in title.lower()
                for k in ("engineer", "developer", "ai", "ml", "python", "software", "backend", "llm")
            ):
                continue

            results.append(
                RawJob(
                    external_id=job_url,
                    title=title,
                    company=company,
                    location=loc,
                    work_mode="Remote",
                    description=strip_html(str(item.get("description") or "")),
                    skills=skills[:12],
                    source=self.source_name,
                    job_url=job_url,
                    apply_url=job_url,
                    posted_at=item.get("pub_date"),
                    is_official_source=False,
                    raw_payload=item,
                )
            )
        return results

