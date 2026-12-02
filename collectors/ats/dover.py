"""Dover startup ATS careers-page API collector."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from collectors.base import BaseCollector, CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import fetch_json_conditional
from models.company import CompanyConfig
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.dover")


class DoverCollector(BaseCollector):
    """Collects jobs from Dover public careers-page JSON API."""

    source_name = "dover"
    BASE_URL = "https://app.dover.com/api/v1/careers-page/{board_token}/jobs"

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
                "Dover collection failed for %s (%s): %s",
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
        if isinstance(payload, list):
            items = payload
        elif isinstance(payload, dict):
            items = payload.get("results") or payload.get("jobs") or []
        else:
            return []

        results: list[RawJob] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            job_id = str(item.get("id") or item.get("slug") or "").strip()
            title = str(item.get("title") or "").strip()
            if not job_id or not title:
                continue

            locs = item.get("locations") or []
            loc_str = None
            is_remote = bool(item.get("is_remote"))
            if isinstance(locs, list) and locs:
                names = [
                    str(x.get("name") if isinstance(x, dict) else x).strip()
                    for x in locs
                    if x
                ]
                loc_str = " | ".join(n for n in names if n) or None
            elif item.get("location"):
                loc_str = str(item.get("location")).strip() or None

            if loc_str and "remote" in loc_str.lower():
                is_remote = True

            job_url = str(
                item.get("url")
                or item.get("apply_url")
                or f"https://app.dover.com/apply/{company.board_token}/{job_id}"
            ).strip()
            desc = str(
                item.get("description")
                or item.get("description_html")
                or item.get("user_provided_description")
                or ""
            )

            results.append(
                RawJob(
                    external_id=job_id,
                    title=title,
                    company=company.company,
                    location=loc_str or ("Remote" if is_remote else None),
                    work_mode="Remote" if is_remote else None,
                    employment_type=item.get("employment_type"),
                    description=desc,
                    source=self.source_name,
                    job_url=job_url,
                    apply_url=job_url,
                    posted_at=item.get("created_at") or item.get("published_at"),
                    updated_at=item.get("updated_at"),
                    is_official_source=True,
                    raw_payload=item,
                )
            )
        return results

