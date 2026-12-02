"""Recruitee public job board API collector."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from collectors.base import BaseCollector, CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import fetch_json_with_retry
from models.company import CompanyConfig
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.recruitee")


class RecruiteeCollector(BaseCollector):
    """Collects jobs from Recruitee public offers API."""

    source_name = "recruitee"
    BASE_URL = "https://{board_token}.recruitee.com/api/offers/"

    async def collect(
        self,
        company: CompanyConfig,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None = None,
    ) -> CollectionOutcome:
        url = self.BASE_URL.format(board_token=company.board_token)
        source_key = f"{self.source_name}:{company.board_token}"
        try:
            payload = await fetch_json_with_retry(client, url, rate_limiter=rate_limiter)
            jobs = self._parse_payload(payload, company)
            return CollectionOutcome(
                source_key=source_key,
                source_name=self.source_name,
                target_name=company.company,
                jobs=jobs,
            )
        except Exception as exc:
            logger.warning(
                "Recruitee collection failed for %s (%s): %s",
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
        offers = payload.get("offers") or []
        results: list[RawJob] = []

        for item in offers:
            if not isinstance(item, dict):
                continue
            job_id = item.get("id")
            title = (item.get("title") or "").strip()
            job_url = (item.get("careers_url") or "").strip()
            if not job_id or not title or not job_url:
                continue

            description_parts = [
                str(item.get("description") or ""),
                str(item.get("requirements") or ""),
            ]
            location = item.get("location") or ", ".join(
                p for p in (item.get("city"), item.get("country")) if p
            )
            work_mode = "Remote" if item.get("remote") is True else (
                "Hybrid" if item.get("hybrid") is True else None
            )

            results.append(
                RawJob(
                    external_id=str(job_id),
                    title=title,
                    company=company.company,
                    location=location or None,
                    work_mode=work_mode,
                    employment_type=item.get("employment_type_code"),
                    description="\n".join(p for p in description_parts if p),
                    source=self.source_name,
                    job_url=job_url,
                    apply_url=(item.get("careers_apply_url") or job_url).strip(),
                    posted_at=item.get("published_at") or item.get("created_at"),
                    updated_at=item.get("updated_at"),
                    department=item.get("department"),
                    is_official_source=True,
                )
            )
        return results

