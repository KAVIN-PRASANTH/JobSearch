"""Ashby public job board API collector."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from collectors.base import BaseCollector, CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import fetch_json_conditional
from models.company import CompanyConfig
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.ashby")


class AshbyCollector(BaseCollector):
    """Collects jobs from Ashby Public Job Board API."""

    source_name = "ashby"
    BASE_URL = "https://api.ashbyhq.com/posting-api/job-board/{board_token}"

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
                params={"includeCompensation": "true"},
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
                "Ashby collection failed for %s (%s): %s",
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
        if not isinstance(payload, dict):
            return []
        raw_items = payload.get("jobs") or []
        results: list[RawJob] = []

        for item in raw_items:
            if not isinstance(item, dict):
                continue
            if item.get("isListed") is False:
                continue

            job_id = item.get("id")
            title = (item.get("title") or "").strip()
            job_url = (item.get("jobUrl") or "").strip()
            if not job_id or not title or not job_url:
                continue

            location_parts: list[str] = []
            primary_loc = item.get("location")
            if primary_loc:
                location_parts.append(str(primary_loc).strip())
            for sec in item.get("secondaryLocations") or []:
                if isinstance(sec, dict) and sec.get("location"):
                    sec_loc = str(sec["location"]).strip()
                    if sec_loc and sec_loc not in location_parts:
                        location_parts.append(sec_loc)
            location = " | ".join(location_parts) if location_parts else None

            work_mode = item.get("workplaceType")
            if not work_mode and item.get("isRemote") is True:
                work_mode = "Remote"

            salary = self._extract_compensation(item.get("compensation"))

            results.append(
                RawJob(
                    external_id=str(job_id),
                    title=title,
                    company=company.company,
                    location=location,
                    work_mode=work_mode,
                    employment_type=item.get("employmentType"),
                    description=item.get("descriptionHtml")
                    or item.get("descriptionPlain")
                    or "",
                    salary=salary,
                    source=self.source_name,
                    job_url=job_url,
                    apply_url=(item.get("applyUrl") or job_url).strip(),
                    posted_at=item.get("publishedAt"),
                    department=item.get("department") or item.get("team"),
                    is_official_source=True,
                )
            )
        return results

    @staticmethod
    def _extract_compensation(comp: Any) -> dict[str, Any] | str | None:
        if not isinstance(comp, dict) or not comp:
            return None
        summary = comp.get("scrapeableCompensationSalarySummary") or comp.get(
            "compensationTierSummary"
        )
        if summary:
            return str(summary)
        return None

