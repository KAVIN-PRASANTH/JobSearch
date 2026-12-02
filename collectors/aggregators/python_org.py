"""Python.org official jobs RSS feed collector."""

from __future__ import annotations

import logging
import re
import time
import xml.etree.ElementTree as ET

import httpx

from collectors.aggregators._feed_utils import safe_find_text, strip_html
from collectors.base import CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import fetch_text_with_retry
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.python_org")

_TITLE_SPLIT_RE = re.compile(r"^(.+?),\s+([^,(]+?)\s*(?:\(([^)]+)\))?$")


class PythonOrgCollector:
    """Collects Python engineering jobs from the official Python.org RSS feed."""

    source_name = "python_org"
    FEED_URL = "https://www.python.org/jobs/feed/rss/"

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
            jobs = self._parse_rss(xml_text)
            return CollectionOutcome(
                source_key="aggregator:python_org",
                source_name=self.source_name,
                target_name="Python.org Jobs",
                jobs=jobs,
                http_requests=1,
                duration_seconds=round(time.monotonic() - started, 3),
            )
        except Exception as exc:
            logger.warning("Python.org collection failed: %s", exc)
            return CollectionOutcome(
                source_key="aggregator:python_org",
                source_name=self.source_name,
                target_name="Python.org Jobs",
                error=str(exc),
                http_requests=1,
                duration_seconds=round(time.monotonic() - started, 3),
            )

    def _parse_rss(self, xml_text: str) -> list[RawJob]:
        root = ET.fromstring(xml_text)
        results: list[RawJob] = []
        for item in root.findall("./channel/item"):
            raw_title = safe_find_text(item, ["title"])
            link = safe_find_text(item, ["link", "guid"])
            if not raw_title or not link:
                continue

            title = raw_title
            company = "Python.org Employer"
            location = "Remote"
            # Format typically: "Senior Python Developer, Acme Corp (Remote / Bengaluru, India)"
            m = _TITLE_SPLIT_RE.match(raw_title)
            if m:
                title = m.group(1).strip() or raw_title
                company = m.group(2).strip() or company
                if m.group(3):
                    location = m.group(3).strip()
            elif "," in raw_title:
                left, right = raw_title.split(",", 1)
                title = left.strip()
                company = right.strip() or company

            pub_date = safe_find_text(item, ["pubDate"])
            desc = strip_html(safe_find_text(item, ["description"]))
            if not m and "telecommute" in desc.lower() and "india" in desc.lower():
                location = "Remote, India"
            work_mode = "Remote" if "remote" in f"{raw_title} {location} {desc}".lower() else None
            ext_id = safe_find_text(item, ["guid"]) or link

            results.append(
                RawJob(
                    external_id=ext_id,
                    title=title,
                    company=company,
                    location=location,
                    work_mode=work_mode,
                    employment_type="Full-time",
                    description=desc,
                    skills=["Python"],
                    source=self.source_name,
                    job_url=link,
                    apply_url=link,
                    posted_at=pub_date or None,
                    is_official_source=False,
                )
            )
        return results

