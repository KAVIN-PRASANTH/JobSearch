"""Locate official career pages from company homepage URLs."""

from __future__ import annotations

import logging
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup


logger = logging.getLogger("job_hunter.discovery.career_page")

_COMMON_CAREER_PATHS = ("/careers", "/jobs", "/company/careers", "/about/careers", "/join-us")
_CAREER_LINK_KEYWORDS = ("career", "careers", "jobs", "join us", "hiring", "openings", "work with us")


class CareerPageFinder:
    """Finds a company's careers URL from its root website."""

    async def find_career_page(
        self, website_url: str, client: httpx.AsyncClient
    ) -> tuple[str | None, str | None]:
        """Return (career_url, html_content) or (None, None) if unreachable."""
        normalized = website_url.strip()
        if not normalized.startswith(("http://", "https://")):
            normalized = f"https://{normalized}"

        homepage_html: str | None = None
        final_home_url = normalized
        try:
            resp = await client.get(normalized, follow_redirects=True)
            if resp.status_code < 400:
                homepage_html = resp.text
                final_home_url = str(resp.url)
        except Exception as exc:
            logger.debug("Failed fetching homepage %s: %s", normalized, exc)

        # 1. Inspect homepage anchors for careers link or embedded ATS link.
        if homepage_html:
            candidate = self._extract_career_link(homepage_html, final_home_url)
            if candidate:
                try:
                    c_resp = await client.get(candidate, follow_redirects=True)
                    if c_resp.status_code < 400:
                        return str(c_resp.url), c_resp.text
                except Exception:
                    pass

        # 2. Probe standard /careers and /jobs routes.
        parsed = urlparse(final_home_url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        for path in _COMMON_CAREER_PATHS:
            probe_url = f"{origin}{path}"
            try:
                p_resp = await client.get(probe_url, follow_redirects=True)
                if p_resp.status_code < 400 and len(p_resp.text) > 200:
                    return str(p_resp.url), p_resp.text
            except Exception:
                continue

        return (final_home_url, homepage_html) if homepage_html else (None, None)

    @staticmethod
    def _extract_career_link(html_text: str, base_url: str) -> str | None:
        soup = BeautifulSoup(html_text, "html.parser")
        for anchor in soup.find_all("a", href=True):
            href = str(anchor["href"]).strip()
            label = anchor.get_text(" ", strip=True).lower()
            full_url = urljoin(base_url, href)
            low_href = full_url.lower()
            if any(
                ats_host in low_href
                for ats_host in (
                    "greenhouse.io",
                    "lever.co",
                    "ashbyhq.com",
                    "smartrecruiters.com",
                    "recruitee.com",
                    "workable.com",
                    "myworkdayjobs.com",
                    "rippling.com",
                    "zohorecruit.com",
                    "zohorecruit.in",
                    "pyjamahr.com",
                    "darwinbox.in",
                )
            ):
                return full_url
            if any(kw in label or kw in low_href for kw in _CAREER_LINK_KEYWORDS):
                return full_url
        return None

