"""HackerEarth hiring challenges and HackerRank recruitment events collectors."""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from collectors.aggregators._feed_utils import strip_html
from collectors.base import CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import fetch_json_with_retry
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.coding_challenges")

_HIRING_HINTS = ("hiring", "recruit", "challenge", "career", "developer", "engineer", "intern", "sde", "job")


class CodingChallengesCollector:
    """Collects hiring challenges from HackerEarth and recruitment events from HackerRank."""

    HACKEREARTH_URL = "https://www.hackerearth.com/chrome-extension/events/"
    HACKERRANK_URL = "https://www.hackerrank.com/rest/contests/upcoming?limit=30"

    async def collect(
        self,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None = None,
        *,
        hackerearth_enabled: bool = True,
        hackerrank_enabled: bool = True,
    ) -> list[CollectionOutcome]:
        outcomes: list[CollectionOutcome] = []
        if hackerearth_enabled:
            outcomes.append(await self._collect_hackerearth(client, rate_limiter))
        if hackerrank_enabled:
            outcomes.append(await self._collect_hackerrank(client, rate_limiter))
        return outcomes

    async def _collect_hackerearth(
        self, client: httpx.AsyncClient, rate_limiter: DomainRateLimiter | None
    ) -> CollectionOutcome:
        started = time.monotonic()
        try:
            payload = await fetch_json_with_retry(
                client, self.HACKEREARTH_URL, rate_limiter=rate_limiter, max_attempts=2
            )
            jobs = self._parse_hackerearth(payload)
            return CollectionOutcome(
                source_key="aggregator:hackerearth",
                source_name="hackerearth",
                target_name="HackerEarth Hiring Challenges",
                jobs=jobs,
                http_requests=1,
                duration_seconds=round(time.monotonic() - started, 3),
            )
        except Exception as exc:
            logger.warning("HackerEarth collection failed: %s", exc)
            return CollectionOutcome(
                source_key="aggregator:hackerearth",
                source_name="hackerearth",
                target_name="HackerEarth Hiring Challenges",
                error=str(exc),
                http_requests=1,
                duration_seconds=round(time.monotonic() - started, 3),
            )

    def _parse_hackerearth(self, payload: Any) -> list[RawJob]:
        if not isinstance(payload, dict):
            return []
        items = payload.get("response") or []
        results: list[RawJob] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            ctype = str(item.get("challenge_type") or "").upper()
            title = str(item.get("title") or "").strip()
            url = str(item.get("url") or "").strip()
            if not title or not url:
                continue
            if "HIRING" not in ctype and "hiring" not in title.lower():
                continue

            desc = strip_html(str(item.get("description") or ""))
            company = str(item.get("organization_name") or title.split(" - ")[0]).strip()
            results.append(
                RawJob(
                    external_id=url,
                    title=title,
                    company=company or "HackerEarth Hiring",
                    location="India (Online Assessment)",
                    work_mode="Remote",
                    employment_type="Full-time",
                    description=f"HackerEarth Hiring Challenge ({ctype})\n{desc}".strip(),
                    source="hackerearth",
                    job_url=url,
                    apply_url=url,
                    posted_at=item.get("start_timestamp"),
                    is_official_source=False,
                )
            )
        return results

    async def _collect_hackerrank(
        self, client: httpx.AsyncClient, rate_limiter: DomainRateLimiter | None
    ) -> CollectionOutcome:
        started = time.monotonic()
        try:
            payload = await fetch_json_with_retry(
                client, self.HACKERRANK_URL, rate_limiter=rate_limiter, max_attempts=2
            )
            jobs = self._parse_hackerrank(payload)
            return CollectionOutcome(
                source_key="aggregator:hackerrank",
                source_name="hackerrank",
                target_name="HackerRank Recruitment Contests",
                jobs=jobs,
                http_requests=1,
                duration_seconds=round(time.monotonic() - started, 3),
            )
        except Exception as exc:
            logger.warning("HackerRank collection failed: %s", exc)
            return CollectionOutcome(
                source_key="aggregator:hackerrank",
                source_name="hackerrank",
                target_name="HackerRank Recruitment Contests",
                error=str(exc),
                http_requests=1,
                duration_seconds=round(time.monotonic() - started, 3),
            )

    def _parse_hackerrank(self, payload: Any) -> list[RawJob]:
        if not isinstance(payload, dict):
            return []
        models = payload.get("models") or []
        results: list[RawJob] = []
        for item in models:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            slug = str(item.get("slug") or "").strip()
            if not name or not slug:
                continue
            desc = strip_html(
                str(item.get("description_html") or item.get("description") or "")
            )
            is_hiring = bool(
                item.get("ask_jobs_profile")
                or item.get("india_codesprint")
                or item.get("organization_name")
                or any(h in f"{name} {desc}".lower() for h in _HIRING_HINTS)
            )
            if not is_hiring:
                continue

            url = f"https://www.hackerrank.com/{slug}"
            company = str(item.get("organization_name") or "HackerRank Hiring").strip()
            results.append(
                RawJob(
                    external_id=str(item.get("id") or slug),
                    title=name,
                    company=company,
                    location="India (Online Assessment)"
                    if item.get("india_codesprint")
                    else "India / Remote",
                    work_mode="Remote",
                    employment_type="Full-time",
                    description=desc,
                    source="hackerrank",
                    job_url=url,
                    apply_url=str(item.get("custom_sign_up_link") or url).strip(),
                    posted_at=item.get("created_at") or item.get("get_starttimeiso"),
                    is_official_source=False,
                )
            )
        return results

