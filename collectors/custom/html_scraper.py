"""BeautifulSoup HTML scraper for custom career pages with JSON-LD & CSS selectors."""

from __future__ import annotations

import json
import logging
import re
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from collectors.base import BaseCollector, CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from models.company import CompanyConfig
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.html_custom")

_ROLE_LINK_HINTS = (
    "/job",
    "/jobs",
    "/career",
    "/careers",
    "/position",
    "/opening",
    "/role",
)


def extract_jobs_from_html(
    html_text: str,
    *,
    base_url: str,
    company: CompanyConfig,
    source_name: str = "custom_html",
) -> list[RawJob]:
    """Parse JobPosting JSON-LD blocks, custom CSS selectors, or job links from HTML."""
    soup = BeautifulSoup(html_text, "html.parser")
    jobs: list[RawJob] = []
    seen_urls: set[str] = set()

    # 1. Schema.org JobPosting JSON-LD (preferred structured representation).
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw_json = (script.string or script.get_text() or "").strip()
        if not raw_json:
            continue
        try:
            parsed = json.loads(raw_json)
        except json.JSONDecodeError:
            continue
        items = parsed if isinstance(parsed, list) else [parsed]
        for node in items:
            if isinstance(node, dict) and "@graph" in node and isinstance(node["@graph"], list):
                items.extend(node["@graph"])
            if not isinstance(node, dict):
                continue
            node_type = node.get("@type")
            if node_type != "JobPosting" and (
                not isinstance(node_type, list) or "JobPosting" not in node_type
            ):
                continue

            title = str(node.get("title") or "").strip()
            job_url = urljoin(base_url, str(node.get("url") or base_url))
            if not title or job_url in seen_urls:
                continue
            seen_urls.add(job_url)

            location = _extract_ld_location(node.get("jobLocation"))
            work_mode = (
                "Remote"
                if str(node.get("jobLocationType") or "").upper() == "TELECOMMUTE"
                else None
            )
            jobs.append(
                RawJob(
                    external_id=str(node.get("identifier") or job_url),
                    title=title,
                    company=company.company,
                    location=location,
                    work_mode=work_mode,
                    employment_type=node.get("employmentType"),
                    description=str(node.get("description") or ""),
                    source=source_name,
                    job_url=job_url,
                    apply_url=job_url,
                    posted_at=node.get("datePosted"),
                    is_official_source=True,
                )
            )

    if jobs:
        return jobs

    # 2. Custom CSS selectors when configured on CompanyConfig.
    selectors = company.custom_selectors or {}
    card_sel = selectors.get("job_card")
    if card_sel:
        title_sel = selectors.get("title", "a, h2, h3")
        link_sel = selectors.get("link", "a")
        loc_sel = selectors.get("location")
        for idx, card in enumerate(soup.select(card_sel), start=1):
            title_el = card.select_one(title_sel)
            link_el = card.select_one(link_sel)
            if not title_el:
                continue
            title = title_el.get_text(" ", strip=True)
            href = link_el.get("href") if link_el else None
            job_url = urljoin(base_url, str(href)) if href else f"{base_url}#job-{idx}"
            if not title or job_url in seen_urls:
                continue
            seen_urls.add(job_url)
            loc_el = card.select_one(loc_sel) if loc_sel else None
            jobs.append(
                RawJob(
                    external_id=job_url,
                    title=title,
                    company=company.company,
                    location=loc_el.get_text(" ", strip=True) if loc_el else None,
                    description=card.get_text(" ", strip=True),
                    source=source_name,
                    job_url=job_url,
                    apply_url=job_url,
                    is_official_source=True,
                )
            )
        return jobs

    # 3. Heuristic anchor link extraction fallback.
    for anchor in soup.find_all("a", href=True):
        href = urljoin(base_url, str(anchor["href"]).strip())
        title = re.sub(r"\s+", " ", anchor.get_text(" ", strip=True))
        if len(title) < 6 or len(title) > 120 or href in seen_urls:
            continue
        parsed_href = urlparse(href)
        if not any(h in parsed_href.path.lower() for h in _ROLE_LINK_HINTS):
            continue
        if any(
            skip in title.lower()
            for skip in ("learn more", "read more", "privacy", "cookie", "login", "sign in")
        ):
            continue
        seen_urls.add(href)
        jobs.append(
            RawJob(
                external_id=href,
                title=title,
                company=company.company,
                source=source_name,
                job_url=href,
                apply_url=href,
                is_official_source=True,
            )
        )

    return jobs


def _extract_ld_location(job_location: Any) -> str | None:
    if isinstance(job_location, list) and job_location:
        job_location = job_location[0]
    if not isinstance(job_location, dict):
        return None
    addr = job_location.get("address")
    if isinstance(addr, dict):
        parts = [
            str(addr.get(k)).strip()
            for k in ("addressLocality", "addressRegion", "addressCountry")
            if addr.get(k)
        ]
        return ", ".join(parts) if parts else None
    return job_location.get("name")


class HTMLCareerScraper(BaseCollector):
    """Collects jobs from static/SSR custom career websites using BeautifulSoup."""

    source_name = "custom_html"

    async def collect(
        self,
        company: CompanyConfig,
        client: httpx.AsyncClient,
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
            if rate_limiter is not None:
                await rate_limiter.acquire(urlparse(target_url).netloc)
            resp = await client.get(target_url, follow_redirects=True)
            resp.raise_for_status()
            jobs = extract_jobs_from_html(
                resp.text,
                base_url=str(resp.url),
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
            logger.warning("HTML custom scraper failed for %s: %s", company.company, exc)
            return CollectionOutcome(
                source_key=source_key,
                source_name=self.source_name,
                target_name=company.company,
                error=str(exc),
            )

