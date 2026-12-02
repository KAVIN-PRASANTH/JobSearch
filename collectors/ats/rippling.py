"""Rippling public ATS job board collector with selective detail fetching."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from bs4 import BeautifulSoup
import httpx

from collectors.ats._helpers import should_fetch_job_detail
from collectors.base import BaseCollector, CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import fetch_json_with_retry
from models.company import CompanyConfig
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.rippling")


class RipplingCollector(BaseCollector):
    """Collects jobs from Rippling's public ATS API with selective detail fetching."""

    source_name = "rippling"
    LIST_URL = "https://api.rippling.com/platform/api/ats/v1/board/{board_token}/jobs"
    DETAIL_URL = (
        "https://api.rippling.com/platform/api/ats/v1/board/{board_token}/jobs/{job_id}"
    )

    def __init__(
        self,
        fetch_details: bool = False,
        detail_location_keywords: list[str] | None = None,
        max_detail_fetches: int = 30,
        detail_concurrency: int = 5,
    ) -> None:
        self.fetch_details = fetch_details
        self.detail_location_keywords = [
            kw.strip().lower()
            for kw in (detail_location_keywords or [])
            if kw and kw.strip()
        ]
        self.max_detail_fetches = max_detail_fetches
        self.detail_concurrency = max(1, detail_concurrency)

    async def collect(
        self,
        company: CompanyConfig,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None = None,
        known_external_ids: set[str] | None = None,
    ) -> CollectionOutcome:
        started = time.monotonic()
        source_key = f"{self.source_name}:{company.board_token}"
        url = self.LIST_URL.format(board_token=company.board_token)
        http_requests = 1

        try:
            payload = await fetch_json_with_retry(
                client,
                url,
                rate_limiter=rate_limiter,
            )
            if not isinstance(payload, list):
                return CollectionOutcome(
                    source_key=source_key,
                    source_name=self.source_name,
                    target_name=company.company,
                    jobs=[],
                    http_requests=http_requests,
                    duration_seconds=round(time.monotonic() - started, 3),
                )

            jobs, detail_requests = await self._build_raw_jobs(
                payload=payload,
                company=company,
                client=client,
                rate_limiter=rate_limiter,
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
                "Rippling collection failed for %s (%s): %s",
                company.company,
                company.board_token,
                exc,
            )
            return CollectionOutcome(
                source_key=source_key,
                source_name=self.source_name,
                target_name=company.company,
                error=str(exc),
                http_requests=http_requests,
                duration_seconds=round(time.monotonic() - started, 3),
            )

    async def _build_raw_jobs(
        self,
        *,
        payload: list[Any],
        company: CompanyConfig,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None,
        known_external_ids: set[str] | None,
    ) -> tuple[list[RawJob], int]:
        detail_targets: dict[int, str] = {}
        for idx, item in enumerate(payload):
            if not isinstance(item, dict):
                continue
            job_id = str(item.get("uuid") or "").strip()
            title = str(item.get("name") or "").strip()
            if not job_id or not title:
                continue
            loc = self._extract_list_location(item.get("workLocation"))
            if should_fetch_job_detail(
                job_id=job_id,
                title=title,
                location=loc,
                fetch_all_details=self.fetch_details,
                detail_location_keywords=self.detail_location_keywords,
                detail_count=len(detail_targets),
                max_detail_fetches=self.max_detail_fetches,
                known_external_ids=known_external_ids,
            ):
                detail_targets[idx] = job_id

        details_by_id: dict[str, dict[str, Any]] = {}
        if detail_targets:
            sem = asyncio.Semaphore(self.detail_concurrency)

            async def _fetch_one(jid: str) -> tuple[str, dict[str, Any] | None]:
                async with sem:
                    detail = await self._fetch_detail(
                        company.board_token, jid, client, rate_limiter
                    )
                    return jid, detail

            fetched = await asyncio.gather(
                *(_fetch_one(jid) for jid in detail_targets.values())
            )
            for jid, detail in fetched:
                if detail:
                    details_by_id[jid] = detail

        results: list[RawJob] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            job_id = str(item.get("uuid") or "").strip()
            title = str(item.get("name") or "").strip()
            job_url = str(
                item.get("url")
                or f"https://ats.rippling.com/{company.board_token}/jobs/{job_id}"
            ).strip()
            if not job_id or not title:
                continue

            detail = details_by_id.get(job_id) or {}
            list_location = self._extract_list_location(item.get("workLocation"))
            location = self._extract_detail_location(detail) or list_location
            description = self._extract_description(detail.get("description"))
            department = self._extract_label(
                detail.get("department") or item.get("department")
            )
            employment_type = self._extract_label(detail.get("employmentType"))
            work_mode = self._infer_work_mode(location, detail.get("jsonLd"))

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
                    job_url=job_url,
                    apply_url=f"{job_url.rstrip('/')}/apply",
                    posted_at=detail.get("createdOn"),
                    updated_at=detail.get("updatedOn"),
                    department=department,
                    is_official_source=True,
                )
            )
        return results, len(detail_targets)

    async def _fetch_detail(
        self,
        board_token: str,
        job_id: str,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None,
    ) -> dict[str, Any] | None:
        detail_url = self.DETAIL_URL.format(board_token=board_token, job_id=job_id)
        try:
            data = await fetch_json_with_retry(
                client,
                detail_url,
                rate_limiter=rate_limiter,
                max_attempts=2,
            )
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    @staticmethod
    def _extract_label(obj: Any) -> str | None:
        if isinstance(obj, dict):
            val = obj.get("label") or obj.get("name") or obj.get("id")
            return str(val).strip() if val else None
        if isinstance(obj, str) and obj.strip():
            return obj.strip()
        return None

    @staticmethod
    def _extract_list_location(obj: Any) -> str | None:
        return RipplingCollector._extract_label(obj)

    @staticmethod
    def _extract_detail_location(detail: dict[str, Any]) -> str | None:
        locs = detail.get("workLocations")
        if isinstance(locs, list):
            parts = [str(x).strip() for x in locs if isinstance(x, str) and x.strip()]
            if parts:
                return "; ".join(parts)
        return RipplingCollector._extract_label(detail.get("workLocation"))

    @staticmethod
    def _extract_description(desc: Any) -> str:
        if isinstance(desc, str):
            return BeautifulSoup(desc, "html.parser").get_text(" ", strip=True)
        if isinstance(desc, dict):
            chunks: list[str] = []
            for key in ("role", "qualifications", "company", "additionalInfo"):
                val = desc.get(key)
                if isinstance(val, str) and val.strip():
                    chunks.append(BeautifulSoup(val, "html.parser").get_text(" ", strip=True))
            if not chunks:
                for val in desc.values():
                    if isinstance(val, str) and val.strip():
                        chunks.append(BeautifulSoup(val, "html.parser").get_text(" ", strip=True))
            return "\n".join(c for c in chunks if c)
        return ""

    @staticmethod
    def _infer_work_mode(location: str | None, json_ld: Any) -> str | None:
        if isinstance(json_ld, dict) and str(json_ld.get("jobLocationType") or "").upper() == "TELECOMMUTE":
            return "Remote"
        if location:
            lower = location.lower()
            if "remote" in lower:
                return "Remote"
            if "hybrid" in lower:
                return "Hybrid"
        return None

