"""Teamtailor ATS RSS jobs feed collector."""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET

import httpx

from collectors.aggregators._feed_utils import safe_find_text, strip_html
from collectors.base import BaseCollector, CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import fetch_text_with_retry
from models.company import CompanyConfig
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.teamtailor")


class TeamtailorCollector(BaseCollector):
    """Collects jobs from Teamtailor public RSS XML endpoint."""

    source_name = "teamtailor"
    RSS_URL = "https://{board_token}.teamtailor.com/jobs.rss"

    async def collect(
        self,
        company: CompanyConfig,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None = None,
    ) -> CollectionOutcome:
        url = self.RSS_URL.format(board_token=company.board_token)
        source_key = f"{self.source_name}:{company.board_token}"
        try:
            xml_text, _ = await fetch_text_with_retry(
                client, url, rate_limiter=rate_limiter
            )
            jobs = self._parse_rss(xml_text, company)
            return CollectionOutcome(
                source_key=source_key,
                source_name=self.source_name,
                target_name=company.company,
                jobs=jobs,
            )
        except Exception as exc:
            logger.warning(
                "Teamtailor collection failed for %s (%s): %s",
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

    def _parse_rss(self, xml_text: str, company: CompanyConfig) -> list[RawJob]:
        if not xml_text or "<rss" not in xml_text.lower():
            return []
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError:
            return []

        results: list[RawJob] = []
        for item in root.findall(".//item"):
            title = safe_find_text(item, ("title",))
            link = safe_find_text(item, ("link",))
            guid = safe_find_text(item, ("guid",)) or link
            if not title or not link:
                continue

            pub_date = safe_find_text(item, ("pubDate",)) or None
            desc_html = safe_find_text(item, ("description",))
            desc = strip_html(desc_html)
            location = None
            work_mode = None
            for child in item:
                tag = child.tag.split("}")[-1].lower()
                txt = (child.text or "").strip()
                if not txt:
                    continue
                if tag in {"location", "city", "locations"} and not location:
                    location = txt
                elif tag == "remotestatus":
                    low = txt.lower()
                    if "fully" in low or "remote" in low:
                        work_mode = "Remote"
                    elif "hybrid" in low:
                        work_mode = "Hybrid"
            if location and "remote" in location.lower() and not work_mode:
                work_mode = "Remote"

            results.append(
                RawJob(
                    external_id=guid or link,
                    title=title,
                    company=company.company,
                    location=location or ("Remote" if work_mode == "Remote" else None),
                    work_mode=work_mode,
                    description=desc,
                    source=self.source_name,
                    job_url=link,
                    apply_url=link,
                    posted_at=pub_date,
                    is_official_source=True,
                )
            )
        return results

