"""Workable public widget API collector."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from collectors.base import BaseCollector, CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import fetch_json_with_retry
from models.company import CompanyConfig
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.workable")


class WorkableCollector(BaseCollector):
    """Collects jobs from Workable public widget API."""

    source_name = "workable"
    BASE_URL = "https://apply.workable.com/api/v1/widget/accounts/{board_token}"

    async def collect(
        self,
        company: CompanyConfig,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None = None,
    ) -> CollectionOutcome:
        url = self.BASE_URL.format(board_token=company.board_token)
        source_key = f"{self.source_name}:{company.board_token}"
        try:
            payload = await fetch_json_with_retry(
                client,
                url,
                rate_limiter=rate_limiter,
                params={"details": "true"},
            )
            jobs = self._parse_payload(payload, company)
            return CollectionOutcome(
                source_key=source_key,
                source_name=self.source_name,
                target_name=company.company,
                jobs=jobs,
            )
        except Exception as exc:
            logger.warning(
                "Workable collection failed for %s (%s): %s",
                company.company,
                company.board_token,
                exc,
            )
            return CollectionOutcome(
                source_key=source_key,
                source_name=self.source_name,
                target_name=company.company,
                error=str(exc),
            )

    def _parse_payload(self, payload: Any, company: CompanyConfig) -> list[RawJob]:
        if not isinstance(payload, dict):
            return []
        raw_jobs = payload.get("jobs") or []
        results: list[RawJob] = []

        for item in raw_jobs:
            if not isinstance(item, dict):
                continue
            shortcode = item.get("shortcode") or item.get("id")
            title = (item.get("title") or "").strip()
            job_url = (
                item.get("url")
                or f"https://apply.workable.com/{company.board_token}/j/{shortcode}/"
            ).strip()
            if not shortcode or not title:
                continue

            loc_parts = [
                str(item.get(k)).strip()
                for k in ("city", "state", "country")
                if item.get(k)
            ]
            location = ", ".join(loc_parts) if loc_parts else None
            work_mode = "Remote" if item.get("telecommuting") is True else None
            description = "\n".join(
                str(item.get(k) or "")
                for k in ("description", "requirements", "benefits")
                if item.get(k)
            )

            results.append(
                RawJob(
                    external_id=str(shortcode),
                    title=title,
                    company=company.company,
                    location=location,
                    work_mode=work_mode,
                    employment_type=item.get("employment_type"),
                    description=description,
                    source=self.source_name,
                    job_url=job_url,
                    apply_url=item.get("application_url") or job_url,
                    posted_at=item.get("published_on"),
                    department=item.get("department"),
                    is_official_source=True,
                )
            )
        return results

