"""Collector for HTML/JSON-LD career portals (Zoho Recruit, PyjamaHR, Darwinbox)."""

from __future__ import annotations

import logging
import time
from typing import Literal

import httpx

from collectors.base import BaseCollector, CollectionOutcome
from collectors.custom.html_scraper import extract_jobs_from_html
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import fetch_text_with_retry
from models.company import CompanyConfig


logger = logging.getLogger("job_hunter.collectors.portal_ats")

_DEFAULT_PORTAL_URLS: dict[str, str] = {
    "zohorecruit": "https://{board_token}.zohorecruit.com/jobs/Careers",
    "pyjamahr": "https://app.pyjamahr.com/careers/{board_token}",
    "darwinbox": "https://{board_token}.darwinbox.in/ms/candidate/careers",
}


class PortalATSCollector(BaseCollector):
    """Collects jobs from career portals exposing HTML or JobPosting JSON-LD."""

    def __init__(self, platform: Literal["zohorecruit", "pyjamahr", "darwinbox"]) -> None:
        self.platform = platform
        self.source_name = platform

    async def collect(
        self,
        company: CompanyConfig,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None = None,
    ) -> CollectionOutcome:
        started = time.monotonic()
        source_key = f"{self.source_name}:{company.board_token}"
        target_url = company.career_url or _DEFAULT_PORTAL_URLS[self.platform].format(
            board_token=company.board_token
        )
        try:
            html_text, final_url = await fetch_text_with_retry(
                client,
                target_url,
                rate_limiter=rate_limiter,
                max_attempts=2,
            )
            jobs = extract_jobs_from_html(
                html_text,
                base_url=final_url,
                company=company,
                source_name=self.source_name,
            )
            return CollectionOutcome(
                source_key=source_key,
                source_name=self.source_name,
                target_name=company.company,
                jobs=jobs,
                http_requests=1,
                duration_seconds=round(time.monotonic() - started, 3),
            )
        except Exception as exc:
            logger.warning(
                "%s collection failed for %s (%s): %s",
                self.platform,
                company.company,
                target_url,
                exc,
            )
            return CollectionOutcome(
                source_key=source_key,
                source_name=self.source_name,
                target_name=company.company,
                error=str(exc),
                http_requests=1,
                duration_seconds=round(time.monotonic() - started, 3),
            )

