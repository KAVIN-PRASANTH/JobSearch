"""Unstop public jobs and hiring-challenges API collector."""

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


logger = logging.getLogger("job_hunter.collectors.unstop")

_GMT_OFFSET_RE = re.compile(r"\s+GMT([+-]\d{4})\b")


def _clean_unstop_timestamp(val: Any) -> str | None:
    if not val:
        return None
    text = str(val).strip()
    return _GMT_OFFSET_RE.sub(r" \1", text) if text else None


class UnstopCollector:
    """Collects open jobs and hiring challenges from Unstop public API."""

    source_name = "unstop"
    API_URL = "https://unstop.com/api/public/opportunity/search-result"

    async def collect(
        self,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None = None,
        *,
        per_page: int = 40,
        pages: int = 2,
        opportunities: tuple[str, ...] = ("jobs", "hiring-challenges"),
        search_terms: tuple[str, ...] = (
            "software",
            "python",
            "ai",
            "developer",
            "machine learning",
            "backend",
            "engineer",
        ),
    ) -> CollectionOutcome:
        started = time.monotonic()
        jobs: list[RawJob] = []
        seen_ids: set[str] = set()
        http_requests = 0
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/plain, */*",
            "Referer": "https://unstop.com/jobs",
            "Origin": "https://unstop.com",
        }

        try:
            queries: list[tuple[str, str | None]] = []
            for kind in opportunities:
                if kind == "jobs" and search_terms:
                    for term in search_terms:
                        queries.append((kind, term))
                else:
                    queries.append((kind, None))

            for kind, term in queries:
                for page in range(1, max(1, pages) + 1):
                    http_requests += 1
                    params: dict[str, Any] = {
                        "opportunity": kind,
                        "per_page": per_page,
                        "page": page,
                        "oppstatus": "open",
                    }
                    if term:
                        params["searchTerm"] = term
                    payload = await fetch_json_with_retry(
                        client,
                        self.API_URL,
                        rate_limiter=rate_limiter,
                        params=params,
                        headers=headers,
                    )
                    rows = (
                        ((payload.get("data") or {}).get("data") or [])
                        if isinstance(payload, dict)
                        else []
                    )
                    for job in self._parse_payload(payload, kind=kind):
                        if job.external_id not in seen_ids:
                            seen_ids.add(job.external_id)
                            jobs.append(job)
                    if not isinstance(rows, list) or len(rows) < per_page:
                        break
            return CollectionOutcome(
                source_key="aggregator:unstop",
                source_name=self.source_name,
                target_name="Unstop",
                jobs=jobs,
                http_requests=http_requests,
                duration_seconds=round(time.monotonic() - started, 3),
            )
        except Exception as exc:
            logger.warning("Unstop collection failed: %s", exc)
            return CollectionOutcome(
                source_key="aggregator:unstop",
                source_name=self.source_name,
                target_name="Unstop",
                error=str(exc),
                http_requests=max(1, http_requests),
                duration_seconds=round(time.monotonic() - started, 3),
            )

    def _parse_payload(self, payload: Any, *, kind: str) -> list[RawJob]:
        if not isinstance(payload, dict):
            return []
        rows = (payload.get("data") or {}).get("data") or []
        if not isinstance(rows, list):
            return []

        results: list[RawJob] = []
        for item in rows:
            if not isinstance(item, dict):
                continue
            ext_id = str(item.get("id") or "").strip()
            title = str(item.get("title") or "").strip()
            org = item.get("organisation") or {}
            company = str(org.get("name") or "").strip() or "Unstop Hiring"
            raw_url = str(item.get("seo_url") or item.get("public_url") or "").strip()
            if raw_url and not raw_url.startswith("http"):
                raw_url = f"https://unstop.com/{raw_url.lstrip('/')}"
            if not ext_id or not title or not raw_url:
                continue

            job_detail = item.get("jobDetail") or {}
            locs = job_detail.get("locations") or item.get("locations") or []
            if isinstance(locs, list) and locs:
                location = ", ".join(str(x).strip() for x in locs if str(x).strip())
            else:
                region = str(item.get("region") or "").strip()
                location = "India (Remote / Online)" if region == "online" else "India"

            jd_type = str(job_detail.get("type") or "").lower()
            work_mode = (
                "Remote"
                if "remote" in jd_type or str(item.get("region") or "").lower() == "online"
                else ("Hybrid" if "hybrid" in jd_type else "Onsite" if jd_type else None)
            )
            timing = str(job_detail.get("timing") or "").lower()
            employment_type = "Full-time" if "full" in timing or kind == "jobs" else None

            desc_parts = [strip_html(str(item.get("details") or ""))]
            min_exp = job_detail.get("min_experience")
            max_exp = job_detail.get("max_experience")
            if min_exp is not None and max_exp is not None:
                desc_parts.append(f"Experience required: {min_exp}-{max_exp} years.")
            elif min_exp is not None:
                desc_parts.append(f"Experience required: {min_exp}+ years.")

            skills = [
                str(s.get("skill") or s.get("name") or s).strip()
                for s in (item.get("required_skills") or [])
                if s
            ]
            if skills:
                desc_parts.append("Skills: " + ", ".join(skills))
            if kind == "hiring-challenges":
                desc_parts.append("Type: Hiring Challenge")

            salary = None
            min_sal = job_detail.get("min_salary")
            max_sal = job_detail.get("max_salary")
            if min_sal or max_sal:
                salary = {
                    "min": min_sal,
                    "max": max_sal,
                    "currency": "INR",
                    "interval": str(job_detail.get("pay_in") or "yearly"),
                }

            results.append(
                RawJob(
                    external_id=ext_id,
                    title=title,
                    company=company,
                    location=location,
                    work_mode=work_mode,
                    employment_type=employment_type,
                    description="\n".join(p for p in desc_parts if p),
                    salary=salary,
                    source=self.source_name,
                    job_url=raw_url,
                    apply_url=raw_url,
                    posted_at=_clean_unstop_timestamp(item.get("approved_date")),
                    updated_at=_clean_unstop_timestamp(item.get("updated_at")),
                    is_official_source=False,
                )
            )
        return results
