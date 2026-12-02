"""WeWorkRemotely public RSS remote programming feed collector."""

from __future__ import annotations

import logging
import time
import xml.etree.ElementTree as ET

import httpx

from collectors.aggregators._feed_utils import (
    safe_find_text,
    split_company_title,
    strip_html,
)
from collectors.base import CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import fetch_text_with_retry
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.weworkremotely")


class WeWorkRemotelyCollector:
    """Collects remote engineering jobs from WeWorkRemotely RSS feeds."""

    source_name = "weworkremotely"
    FEED_URLS = (
        "https://weworkremotely.com/categories/remote-programming-jobs.rss",
    )

    async def collect(
        self,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None = None,
    ) -> CollectionOutcome:
        started = time.monotonic()
        jobs: list[RawJob] = []
        http_requests = 0
        try:
            for url in self.FEED_URLS:
                http_requests += 1
                xml_text, _ = await fetch_text_with_retry(
                    client, url, rate_limiter=rate_limiter, max_attempts=2
                )
                jobs.extend(self._parse_rss(xml_text))
            return CollectionOutcome(
                source_key="aggregator:weworkremotely",
                source_name=self.source_name,
                target_name="WeWorkRemotely",
                jobs=jobs,
                http_requests=http_requests,
                duration_seconds=round(time.monotonic() - started, 3),
            )
        except Exception as exc:
            logger.warning("WeWorkRemotely collection failed: %s", exc)
            return CollectionOutcome(
                source_key="aggregator:weworkremotely",
                source_name=self.source_name,
                target_name="WeWorkRemotely",
                error=str(exc),
                http_requests=max(1, http_requests),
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
            company, title = split_company_title(raw_title)
            region = safe_find_text(item, ["region"]) or "Remote"
            pub_date = safe_find_text(item, ["pubDate"])
            desc = strip_html(safe_find_text(item, ["description"]))
            ext_id = safe_find_text(item, ["guid"]) or link
            results.append(
                RawJob(
                    external_id=ext_id,
                    title=title,
                    company=company,
                    location=region,
                    work_mode="Remote",
                    description=desc,
                    source=self.source_name,
                    job_url=link,
                    apply_url=link,
                    posted_at=pub_date or None,
                    is_official_source=False,
                )
            )
        return results

