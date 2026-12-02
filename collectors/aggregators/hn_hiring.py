"""HackerNews 'Who is hiring?' monthly thread collector via official Algolia API."""

from __future__ import annotations

import logging
import re
import time
from typing import Any

import httpx

from collectors.aggregators._feed_utils import strip_html
from collectors.base import CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import fetch_json_with_retry
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.hn_hiring")

_INDIA_HINT_RE = re.compile(
    r"\b(?:india|bengaluru|bangalore|chennai|coimbatore|remote\s*india)\b",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://[^\s<>\"')]+", re.IGNORECASE)


class HNHiringCollector:
    """Collects India & Remote-India startup roles from HackerNews Who Is Hiring threads."""

    source_name = "hn_hiring"
    STORY_SEARCH_URL = (
        "https://hn.algolia.com/api/v1/search?tags=story,author_whoishiring&hitsPerPage=1"
    )
    COMMENT_SEARCH_URL = "https://hn.algolia.com/api/v1/search"

    async def collect(
        self,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None = None,
        *,
        max_comments: int = 150,
    ) -> CollectionOutcome:
        started = time.monotonic()
        http_requests = 0
        try:
            http_requests += 1
            story_payload = await fetch_json_with_retry(
                client, self.STORY_SEARCH_URL, rate_limiter=rate_limiter, max_attempts=2
            )
            hits = (
                story_payload.get("hits") or []
                if isinstance(story_payload, dict)
                else []
            )
            if not hits or not isinstance(hits[0], dict):
                return CollectionOutcome(
                    source_key="aggregator:hn_hiring",
                    source_name=self.source_name,
                    target_name="HN Who Is Hiring",
                    jobs=[],
                    http_requests=http_requests,
                    duration_seconds=round(time.monotonic() - started, 3),
                )

            story_id = str(hits[0].get("objectID") or "").strip()
            if not story_id:
                return CollectionOutcome(
                    source_key="aggregator:hn_hiring",
                    source_name=self.source_name,
                    target_name="HN Who Is Hiring",
                    jobs=[],
                    http_requests=http_requests,
                    duration_seconds=round(time.monotonic() - started, 3),
                )

            http_requests += 1
            comments_payload = await fetch_json_with_retry(
                client,
                self.COMMENT_SEARCH_URL,
                rate_limiter=rate_limiter,
                params={
                    "tags": f"comment,story_{story_id}",
                    "hitsPerPage": min(max(20, max_comments), 250),
                },
                max_attempts=2,
            )
            jobs = self._parse_comments(comments_payload)
            return CollectionOutcome(
                source_key="aggregator:hn_hiring",
                source_name=self.source_name,
                target_name="HN Who Is Hiring",
                jobs=jobs,
                http_requests=http_requests,
                duration_seconds=round(time.monotonic() - started, 3),
            )
        except Exception as exc:
            logger.warning("HN Hiring collection failed: %s", exc)
            return CollectionOutcome(
                source_key="aggregator:hn_hiring",
                source_name=self.source_name,
                target_name="HN Who Is Hiring",
                error=str(exc),
                http_requests=max(1, http_requests),
                duration_seconds=round(time.monotonic() - started, 3),
            )

    def _parse_comments(self, payload: Any) -> list[RawJob]:
        if not isinstance(payload, dict):
            return []
        hits = payload.get("hits") or []
        if not isinstance(hits, list):
            return []

        results: list[RawJob] = []
        for item in hits:
            if not isinstance(item, dict):
                continue
            comment_id = str(item.get("objectID") or "").strip()
            raw_html = str(item.get("comment_text") or "")
            plain = strip_html(raw_html)
            if not comment_id or not plain or not _INDIA_HINT_RE.search(plain):
                continue

            lines = [ln.strip() for ln in plain.splitlines() if ln.strip()]
            header = lines[0] if lines else plain[:140]
            parts = [p.strip() for p in re.split(r"\s*\|\s*", header) if p.strip()]

            company = parts[0][:80] if parts else "HN Startup"
            title = parts[1][:120] if len(parts) >= 2 else "Software / AI Engineer"
            location = "India"
            for part in parts[1:]:
                if _INDIA_HINT_RE.search(part):
                    location = part[:100]
                    break
            if "bengaluru" in plain.lower() or "bangalore" in plain.lower():
                if "india" == location.lower():
                    location = "Bengaluru, India"
            elif "chennai" in plain.lower() and "india" == location.lower():
                location = "Chennai, India"

            work_mode = "Remote" if "remote" in header.lower() else None
            hn_url = f"https://news.ycombinator.com/item?id={comment_id}"
            urls = _URL_RE.findall(plain)
            apply_url = urls[0] if urls else hn_url

            results.append(
                RawJob(
                    external_id=comment_id,
                    title=title,
                    company=company,
                    location=location,
                    work_mode=work_mode,
                    employment_type="Full-time",
                    description=plain,
                    source=self.source_name,
                    job_url=hn_url,
                    apply_url=apply_url,
                    posted_at=item.get("created_at"),
                    is_official_source=False,
                )
            )
        return results

