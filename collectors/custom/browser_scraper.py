"""Playwright headless browser scraper for JS-rendered custom career pages."""

from __future__ import annotations

import logging

import httpx

from collectors.base import BaseCollector, CollectionOutcome
from collectors.custom.html_scraper import extract_jobs_from_html
from core.rate_limiter import DomainRateLimiter
from models.company import CompanyConfig


logger = logging.getLogger("job_hunter.collectors.browser_custom")


class PlaywrightCareerScraper(BaseCollector):
    """Renders JS-heavy career pages in Chromium and extracts structured jobs."""

    source_name = "custom_browser"

    def __init__(self, timeout_ms: int = 25000) -> None:
        self.timeout_ms = timeout_ms

    async def collect(
        self,
        company: CompanyConfig,
        client: httpx.AsyncClient,  # unused by Playwright, kept for BaseCollector contract
        rate_limiter: DomainRateLimiter | None = None,
    ) -> CollectionOutcome:
        target_url = company.career_url or company.website
        source_key = f"custom:{company.board_token}"
        if not target_url:
            return CollectionOutcome(
                source_key=source_key,
                source_name=self.source_name,
                target_name=company.company,
                error="No career_url or website configured",
            )

        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            return CollectionOutcome(
                source_key=source_key,
                source_name=self.source_name,
                target_name=company.company,
                error=f"Playwright unavailable: {exc}",
            )

        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                try:
                    page = await browser.new_page()
                    await page.goto(
                        target_url,
                        wait_until="networkidle",
                        timeout=self.timeout_ms,
                    )
                    html_text = await page.content()
                    final_url = page.url
                finally:
                    await browser.close()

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
            )
        except Exception as exc:
            logger.warning(
                "Playwright custom scraper failed for %s: %s", company.company, exc
            )
            return CollectionOutcome(
                source_key=source_key,
                source_name=self.source_name,
                target_name=company.company,
                error=str(exc),
            )

