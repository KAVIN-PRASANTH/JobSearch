"""Lever public postings API collector."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

import httpx

from collectors.base import BaseCollector, CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import fetch_json_conditional
from models.company import CompanyConfig
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.lever")


class LeverCollector(BaseCollector):
    """Collects jobs from Lever Postings API v0."""

    source_name = "lever"
    BASE_URL = "https://api.lever.co/v0/postings/{board_token}"

    async def collect(
        self,
        company: CompanyConfig,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None = None,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> CollectionOutcome:
        url = self.BASE_URL.format(board_token=company.board_token)
        source_key = f"{self.source_name}:{company.board_token}"
        try:
            payload, not_modified, new_etag, new_lm = await fetch_json_conditional(
                client,
                url,
                rate_limiter=rate_limiter,
                params={"mode": "json"},
                etag=etag,
                last_modified=last_modified,
            )
            if not_modified:
                return CollectionOutcome(
                    source_key=source_key,
                    source_name=self.source_name,
                    target_name=company.company,
                    jobs=[],
                    not_modified=True,
                    etag=new_etag,
                    last_modified=new_lm,
                )
            jobs = self._parse_payload(payload, company)
            return CollectionOutcome(
                source_key=source_key,
                source_name=self.source_name,
                target_name=company.company,
                jobs=jobs,
                etag=new_etag,
                last_modified=new_lm,
            )
        except Exception as exc:
            logger.warning(
                "Lever collection failed for %s (%s): %s",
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

    def _parse_payload(
        self, payload: Any, company: CompanyConfig
    ) -> list[RawJob]:
        if not isinstance(payload, list):
            return []
        results: list[RawJob] = []

        for item in payload:
            if not isinstance(item, dict):
                continue
            job_id = item.get("id")
            title = (item.get("text") or "").strip()
            job_url = (item.get("hostedUrl") or "").strip()
            if not job_id or not title or not job_url:
                continue

            categories = item.get("categories") or {}
            if not isinstance(categories, dict):
                categories = {}

            location = categories.get("location")
            all_locations = categories.get("allLocations") or []
            if not location and isinstance(all_locations, list) and all_locations:
                location = " | ".join(str(loc) for loc in all_locations if loc)

            posted_at: str | None = None
            created_at = item.get("createdAt")
            if isinstance(created_at, (int, float)) and created_at > 0:
                posted_at = datetime.fromtimestamp(
                    created_at / 1000.0, tz=timezone.utc
                ).isoformat()

            salary = item.get("salaryRange")
            if not isinstance(salary, dict) or not salary:
                salary = None

            description = self._combine_description(item)

            results.append(
                RawJob(
                    external_id=str(job_id),
                    title=title,
                    company=company.company,
                    location=location,
                    work_mode=item.get("workplaceType"),
                    employment_type=categories.get("commitment"),
                    description=description,
                    salary=salary,
                    source=self.source_name,
                    job_url=job_url,
                    apply_url=(item.get("applyUrl") or job_url).strip(),
                    posted_at=posted_at,
                    department=categories.get("department") or categories.get("team"),
                    is_official_source=True,
                )
            )
        return results

    @staticmethod
    def _combine_description(item: dict[str, Any]) -> str:
        parts: list[str] = []
        intro = item.get("description") or item.get("descriptionPlain")
        if intro:
            parts.append(str(intro))

        for section in item.get("lists") or []:
            if not isinstance(section, dict):
                continue
            heading = section.get("text")
            content = section.get("content")
            if heading:
                parts.append(f"<h3>{heading}</h3>")
            if content:
                parts.append(str(content))

        additional = item.get("additional") or item.get("additionalPlain")
        if additional:
            parts.append(str(additional))

        return "\n".join(parts)

