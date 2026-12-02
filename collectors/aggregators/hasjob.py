"""HasJob (India startup engineering board) public Atom feed collector."""

from __future__ import annotations

import logging
import time
import xml.etree.ElementTree as ET

import httpx

from collectors.aggregators._feed_utils import strip_html
from collectors.base import CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import fetch_text_with_retry
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.hasjob")
_ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}


class HasJobCollector:
    """Collects recent Indian startup jobs from HasJob Atom feed."""

    source_name = "hasjob"
    FEED_URL = "https://hasjob.co/feed"

    async def collect(
        self,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None = None,
    ) -> CollectionOutcome:
        started = time.monotonic()
        try:
            xml_text, _ = await fetch_text_with_retry(
                client, self.FEED_URL, rate_limiter=rate_limiter, max_attempts=2
            )
            jobs = self._parse_atom(xml_text)
            return CollectionOutcome(
                source_key="aggregator:hasjob",
                source_name=self.source_name,
                target_name="HasJob",
                jobs=jobs,
                http_requests=1,
                duration_seconds=round(time.monotonic() - started, 3),
            )
        except Exception as exc:
            logger.warning("HasJob collection failed: %s", exc)
            return CollectionOutcome(
                source_key="aggregator:hasjob",
                source_name=self.source_name,
                target_name="HasJob",
                error=str(exc),
                http_requests=1,
                duration_seconds=round(time.monotonic() - started, 3),
            )

    def _parse_atom(self, xml_text: str) -> list[RawJob]:
        root = ET.fromstring(xml_text)
        results: list[RawJob] = []
        for entry in root.findall("atom:entry", _ATOM_NS):
            raw_title = (entry.findtext("atom:title", default="", namespaces=_ATOM_NS) or "").strip()
            link_el = entry.find("atom:link[@href]", _ATOM_NS)
            link = (link_el.attrib.get("href") if link_el is not None else "") or ""
            ext_id = (entry.findtext("atom:id", default="", namespaces=_ATOM_NS) or link).strip()
            if not raw_title or not link:
                continue

            author_name = (
                entry.findtext("atom:author/atom:name", default="", namespaces=_ATOM_NS)
                or ""
            ).strip()
            title = raw_title
            company = author_name or "HasJob Employer"
            location = "India"
            # HasJob titles often use 'Role at Company, Location' or 'Role (Location)'
            if " at " in raw_title and not author_name:
                left, right = raw_title.split(" at ", 1)
                title = left.strip()
                if "," in right:
                    comp_part, loc_part = right.split(",", 1)
                    company = comp_part.strip() or company
                    location = loc_part.strip() or location
                else:
                    company = right.strip() or company

            published = (
                entry.findtext("atom:published", default="", namespaces=_ATOM_NS) or ""
            ).strip() or None
            updated = (
                entry.findtext("atom:updated", default="", namespaces=_ATOM_NS) or ""
            ).strip() or None
            desc = strip_html(
                entry.findtext("atom:content", default="", namespaces=_ATOM_NS)
                or entry.findtext("atom:summary", default="", namespaces=_ATOM_NS)
            )
            results.append(
                RawJob(
                    external_id=ext_id,
                    title=title,
                    company=company,
                    location=location,
                    description=desc,
                    source=self.source_name,
                    job_url=link,
                    apply_url=link,
                    posted_at=published,
                    updated_at=updated,
                    is_official_source=False,
                )
            )
        return results

