"""Adzuna Jobs API collector (India & global, requires ADZUNA_APP_ID / ADZUNA_APP_KEY)."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from collectors.base import CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import fetch_json_with_retry
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.adzuna")


class AdzunaCollector:
    """Collects jobs from Adzuna Search API when credentials are configured."""

    source_name = "adzuna"
    API_URL = "https://api.adzuna.com/v1/api/jobs/{country}/search/1"

    def __init__(self, app_id: str | None, app_key: str | None) -> None:
        self.app_id = (app_id or "").strip()
        self.app_key = (app_key or "").strip()

    @property
    def is_configured(self) -> bool:
        return bool(self.app_id and self.app_key)

    async def collect(
        self,
        client: httpx.AsyncClient,
        *,
        queries: list[str],
        country: str = "in",
        rate_limiter: DomainRateLimiter | None = None,
    ) -> CollectionOutcome | None:
        if not self.is_configured:
            logger.debug("Adzuna credentials not configured; skipping.")
            return None

        url = self.API_URL.format(country=country)
        collected: list[RawJob] = []
        errors: list[str] = []

        for query in queries:
            try:
                payload = await fetch_json_with_retry(
                    client,
                    url,
                    rate_limiter=rate_limiter,
                    params={
                        "app_id": self.app_id,
                        "app_key": self.app_key,
                        "what": query,
                        "results_per_page": 25,
                    },
                )
                collected.extend(self._parse_payload(payload))
            except Exception as exc:
                errors.append(f"{query}: {exc}")

        if not collected and errors:
            return CollectionOutcome(
                source_key="aggregator:adzuna",
                source_name=self.source_name,
                target_name="Adzuna",
                error="; ".join(errors[:3]),
            )

        return CollectionOutcome(
            source_key="aggregator:adzuna",
            source_name=self.source_name,
            target_name="Adzuna",
            jobs=collected,
        )

    def _parse_payload(self, payload: Any) -> list[RawJob]:
        if not isinstance(payload, dict):
            return []
        jobs: list[RawJob] = []
        for item in payload.get("results") or []:
            if not isinstance(item, dict):
                continue
            ext_id = str(item.get("id") or "")
            title = str(item.get("title") or "").strip()
            company = str((item.get("company") or {}).get("display_name") or "").strip()
            job_url = str(item.get("redirect_url") or "").strip()
            if not ext_id or not title or not company or not job_url:
                continue

            salary = None
            if item.get("salary_min") or item.get("salary_max"):
                salary = {
                    "min": item.get("salary_min"),
                    "max": item.get("salary_max"),
                    "currency": "INR",
                    "interval": "yearly",
                }

            jobs.append(
                RawJob(
                    external_id=ext_id,
                    title=title,
                    company=company,
                    location=(item.get("location") or {}).get("display_name"),
                    employment_type=item.get("contract_time"),
                    description=str(item.get("description") or ""),
                    salary=salary,
                    source=self.source_name,
                    job_url=job_url,
                    apply_url=job_url,
                    posted_at=item.get("created"),
                    is_official_source=False,
                )
            )
        return jobs

