"""SmartRecruiters public postings API collector."""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from collectors.ats._helpers import should_fetch_job_detail
from collectors.base import BaseCollector, CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import fetch_json_with_retry
from models.company import CompanyConfig
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.smartrecruiters")


class SmartRecruitersCollector(BaseCollector):
    """Collects jobs from SmartRecruiters Public Postings API v1."""

    source_name = "smartrecruiters"
    LIST_URL = "https://api.smartrecruiters.com/v1/companies/{board_token}/postings"
    DETAIL_URL = (
        "https://api.smartrecruiters.com/v1/companies/{board_token}/postings/{job_id}"
    )

    def __init__(
        self,
        fetch_details: bool = False,
        max_pages: int = 10,
        detail_location_keywords: list[str] | None = None,
        max_detail_fetches: int = 30,
    ) -> None:
        self.fetch_details = fetch_details
        self.max_pages = max_pages
        self.detail_location_keywords = [
            kw.lower() for kw in (detail_location_keywords or [])
        ]
        self.max_detail_fetches = max_detail_fetches

    async def collect(
        self,
        company: CompanyConfig,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None = None,
        known_external_ids: set[str] | None = None,
    ) -> CollectionOutcome:
        started = time.monotonic()
        url = self.LIST_URL.format(board_token=company.board_token)
        source_key = f"{self.source_name}:{company.board_token}"
        all_items: list[dict[str, Any]] = []
        http_requests = 0

        try:
            offset = 0
            limit = 100
            for _ in range(self.max_pages):
                http_requests += 1
                payload = await fetch_json_with_retry(
                    client,
                    url,
                    rate_limiter=rate_limiter,
                    params={"offset": offset, "limit": limit},
                )
                if not isinstance(payload, dict):
                    break
                batch = payload.get("content") or []
                if not isinstance(batch, list) or not batch:
                    break
                all_items.extend(item for item in batch if isinstance(item, dict))
                total_found = int(payload.get("totalFound") or len(all_items))
                offset += len(batch)
                if offset >= total_found:
                    break

            jobs, detail_requests = await self._build_raw_jobs(
                all_items,
                company,
                client,
                rate_limiter,
                known_external_ids=known_external_ids,
            )
            http_requests += detail_requests
            return CollectionOutcome(
                source_key=source_key,
                source_name=self.source_name,
                target_name=company.company,
                jobs=jobs,
                http_requests=http_requests,
                duration_seconds=round(time.monotonic() - started, 3),
            )
        except Exception as exc:
            logger.warning(
                "SmartRecruiters collection failed for %s (%s): %s",
                company.company,
                company.board_token,
                exc,
            )
            return CollectionOutcome(
                source_key=source_key,
                source_name=self.source_name,
                target_name=company.company,
                error=str(exc),
                http_requests=max(1, http_requests),
                duration_seconds=round(time.monotonic() - started, 3),
            )

    async def _build_raw_jobs(
        self,
        items: list[dict[str, Any]],
        company: CompanyConfig,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None,
        known_external_ids: set[str] | None = None,
    ) -> tuple[list[RawJob], int]:
        results: list[RawJob] = []
        detail_count = 0

        for item in items:
            job_id = str(item.get("id") or item.get("uuid") or "").strip()
            title = (item.get("name") or "").strip()
            if not job_id or not title:
                continue

            loc_obj = item.get("location") or {}
            location = self._format_location(loc_obj)
            public_url = (
                f"https://jobs.smartrecruiters.com/{company.board_token}/{job_id}"
            )
            apply_url = public_url
            description = ""

            should_fetch = should_fetch_job_detail(
                job_id=job_id,
                title=title,
                location=location,
                fetch_all_details=self.fetch_details,
                detail_location_keywords=self.detail_location_keywords,
                detail_count=detail_count,
                max_detail_fetches=self.max_detail_fetches,
                known_external_ids=known_external_ids,
            )

            if should_fetch:
                detail_count += 1
                detail = await self._fetch_detail(
                    company.board_token, job_id, client, rate_limiter
                )
                if detail:
                    public_url = detail.get("postingUrl") or public_url
                    apply_url = detail.get("applyUrl") or public_url
                    description = self._extract_detail_description(detail)

            work_mode = self._extract_work_mode(loc_obj)
            employment_type = (item.get("typeOfEmployment") or {}).get("label")
            department = (item.get("department") or {}).get("label")

            results.append(
                RawJob(
                    external_id=job_id,
                    title=title,
                    company=company.company,
                    location=location,
                    work_mode=work_mode,
                    employment_type=employment_type,
                    description=description,
                    source=self.source_name,
                    job_url=public_url,
                    apply_url=apply_url,
                    posted_at=item.get("releasedDate"),
                    requisition_id=item.get("refNumber"),
                    department=department,
                    is_official_source=True,
                )
            )
        return results, detail_count

    async def _fetch_detail(
        self,
        board_token: str,
        job_id: str,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None,
    ) -> dict[str, Any] | None:
        detail_url = self.DETAIL_URL.format(
            board_token=board_token, job_id=job_id
        )
        try:
            data = await fetch_json_with_retry(
                client, detail_url, rate_limiter=rate_limiter, max_attempts=2
            )
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    @staticmethod
    def _extract_detail_description(detail: dict[str, Any]) -> str:
        sections = (detail.get("jobAd") or {}).get("sections") or {}
        if not isinstance(sections, dict):
            return ""
        parts: list[str] = []
        for key in (
            "companyDescription",
            "jobDescription",
            "qualifications",
            "additionalInformation",
        ):
            sec = sections.get(key)
            if isinstance(sec, dict) and sec.get("text"):
                parts.append(str(sec["text"]))
        return "\n".join(parts)

    @staticmethod
    def _format_location(loc_obj: Any) -> str | None:
        if not isinstance(loc_obj, dict):
            return None
        full = loc_obj.get("fullLocation")
        if full:
            return str(full).strip()
        parts = [
            str(loc_obj.get(k)).strip()
            for k in ("city", "region", "country")
            if loc_obj.get(k)
        ]
        return ", ".join(parts) if parts else None

    @staticmethod
    def _extract_work_mode(loc_obj: Any) -> str | None:
        if not isinstance(loc_obj, dict):
            return None
        if loc_obj.get("remote") is True:
            return "Remote"
        if loc_obj.get("hybrid") is True:
            return "Hybrid"
        return None

