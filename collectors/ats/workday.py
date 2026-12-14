"""Workday CXS company-specific JSON adapter."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from collectors.base import BaseCollector, CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import post_json_with_retry
from models.company import CompanyConfig
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.workday")


class WorkdayCollector(BaseCollector):
    """Collects jobs from Workday CXS JSON postings endpoints."""

    source_name = "workday"

    def __init__(self, page_size: int = 20, max_pages: int = 2) -> None:
        self.page_size = page_size
        self.max_pages = max_pages

    def _resolve_endpoint(self, company: CompanyConfig) -> tuple[str, str]:
        """Return (api_url, web_base_url) from career_url or explicit Workday fields."""
        if company.career_url and "myworkdayjobs.com" in company.career_url:
            parsed = urlparse(company.career_url)
            host = parsed.netloc
            tenant = host.split(".")[0]
            path_parts = [p for p in parsed.path.split("/") if p]
            site = company.workday_site or (
                path_parts[-1] if path_parts else "External"
            )
            api_url = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
            base_url = f"https://{host}"
            return api_url, base_url

        subdomain = company.workday_subdomain or "wd5"
        tenant = company.board_token
        site = company.workday_site or "External"
        host = f"{tenant}.{subdomain}.myworkdayjobs.com"
        return f"https://{host}/wday/cxs/{tenant}/{site}/jobs", f"https://{host}"

    async def collect(
        self,
        company: CompanyConfig,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None = None,
    ) -> CollectionOutcome:
        started = time.monotonic()
        api_url, web_base = self._resolve_endpoint(company)
        source_key = f"{self.source_name}:{company.board_token}"
        http_requests = 0

        try:
            all_postings: list[dict[str, Any]] = []
            for page in range(self.max_pages):
                if page > 0:
                    await asyncio.sleep(0.8)
                offset = page * self.page_size
                http_requests += 1
                payload = await post_json_with_retry(
                    client,
                    api_url,
                    json_body={
                        "appliedFacets": {},
                        "limit": self.page_size,
                        "offset": offset,
                        "searchText": "",
                    },
                    rate_limiter=rate_limiter,
                    headers={
                        "Accept": "application/json",
                        "Content-Type": "application/json",
                    },
                    max_attempts=1,
                )
                postings = payload.get("jobPostings") or []
                if not postings:
                    break
                all_postings.extend(p for p in postings if isinstance(p, dict))
                total = int(payload.get("total") or len(all_postings))
                if offset + len(postings) >= total:
                    break

            jobs = self._parse_postings(all_postings, company, web_base)
            return CollectionOutcome(
                source_key=source_key,
                source_name=self.source_name,
                target_name=company.company,
                jobs=jobs,
                http_requests=http_requests,
                duration_seconds=round(time.monotonic() - started, 3),
            )
        except Exception as exc:
            err_msg = str(exc).strip() or type(exc).__name__
            logger.warning(
                "Workday collection failed for %s (%s): %s",
                company.company,
                company.board_token,
                err_msg,
            )
            return CollectionOutcome(
                source_key=source_key,
                source_name=self.source_name,
                target_name=company.company,
                error=err_msg,
                http_requests=max(1, http_requests),
                duration_seconds=round(time.monotonic() - started, 3),
            )

    def _parse_postings(
        self,
        postings: list[dict[str, Any]],
        company: CompanyConfig,
        web_base: str,
    ) -> list[RawJob]:
        results: list[RawJob] = []
        for item in postings:
            title = (item.get("title") or "").strip()
            ext_path = (item.get("externalPath") or "").strip()
            if not title or not ext_path:
                continue

            bullet_fields = item.get("bulletFields") or []
            req_id = str(bullet_fields[0]) if bullet_fields else None
            external_id = req_id or ext_path
            job_url = (
                ext_path if ext_path.startswith("http") else f"{web_base}{ext_path}"
            )
            location = item.get("locationsText")

            results.append(
                RawJob(
                    external_id=str(external_id),
                    title=title,
                    company=company.company,
                    location=str(location).strip() if location else None,
                    description="",
                    source=self.source_name,
                    job_url=job_url,
                    apply_url=job_url,
                    posted_at=item.get("postedOn"),
                    requisition_id=req_id,
                    is_official_source=True,
                )
            )
        return results

