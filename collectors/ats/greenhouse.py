"""Greenhouse public job board API collector."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from collectors.base import BaseCollector, CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import fetch_json_conditional
from models.company import CompanyConfig
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.greenhouse")


class GreenhouseCollector(BaseCollector):
    """Collects jobs from Greenhouse Boards API v1."""

    source_name = "greenhouse"
    BASE_URL = "https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs"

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
                params={"content": "true"},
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
                "Greenhouse collection failed for %s (%s): %s",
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
            job_id = item.get("id")
            title = (item.get("title") or "").strip()
            job_url = (item.get("absolute_url") or "").strip()
            if not job_id or not title or not job_url:
                continue

            location_obj = item.get("location") or {}
            location_name = (
                location_obj.get("name")
                if isinstance(location_obj, dict)
                else None
            )
            departments = [
                d.get("name")
                for d in (item.get("departments") or [])
                if isinstance(d, dict) and d.get("name")
            ]
            work_mode, employment_type = self._extract_metadata(
                item.get("metadata")
            )

            results.append(
                RawJob(
                    external_id=str(job_id),
                    title=title,
                    company=company.company,
                    location=location_name,
                    work_mode=work_mode,
                    employment_type=employment_type,
                    description=item.get("content") or "",
                    source=self.source_name,
                    job_url=job_url,
                    apply_url=job_url,
                    posted_at=item.get("first_published"),
                    updated_at=item.get("updated_at"),
                    requisition_id=item.get("requisition_id"),
                    department=", ".join(departments) if departments else None,
                    is_official_source=True,
                )
            )
        return results

    @staticmethod
    def _extract_metadata(metadata: Any) -> tuple[str | None, str | None]:
        if not isinstance(metadata, list):
            return None, None
        work_mode: str | None = None
        employment_type: str | None = None
        for entry in metadata:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "").lower()
            value = entry.get("value")
            if value is None:
                continue
            value_str = str(value).strip()
            if not value_str:
                continue
            if "employment" in name or "job type" in name:
                employment_type = value_str
            elif "workplace" in name or "work mode" in name or "remote" in name:
                work_mode = value_str
        return work_mode, employment_type

