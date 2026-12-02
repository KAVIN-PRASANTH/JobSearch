"""Deterministic Python endpoint verification for discovered ATS boards."""

from __future__ import annotations

import logging
from typing import Any, Literal

import httpx

from collectors.custom.html_scraper import extract_jobs_from_html
from discovery.ats_detector import ATSDetectionResult
from models.company import CompanyConfig


logger = logging.getLogger("job_hunter.discovery.validator")

_INDIA_OR_GLOBAL_REMOTE_HINTS = (
    "india",
    "bengaluru",
    "bangalore",
    "chennai",
    "coimbatore",
    "madurai",
    "trichy",
    "tiruchirappalli",
    "salem",
    "hosur",
    "vellore",
    "tamil nadu",
    "anywhere",
    "worldwide",
    "global",
    "apac",
)


def _has_india_or_remote_presence(items: list[Any]) -> bool:
    """Inspect validated API items in-memory to detect India or global-remote job locations."""
    for item in items[:150]:
        if not isinstance(item, dict):
            continue
        blob = " ".join(
            str(item.get(k) or "")
            for k in (
                "location",
                "locations",
                "workLocation",
                "workLocations",
                "categories",
                "city",
                "country",
                "region",
            )
        ).lower()
        if any(hint in blob for hint in _INDIA_OR_GLOBAL_REMOTE_HINTS):
            return True
    return False


class EndpointValidator:
    """Verifies candidate ATS endpoints over HTTPS before saving to companies.json."""

    async def validate(
        self,
        *,
        company_name: str,
        website: str,
        candidate: ATSDetectionResult,
        client: httpx.AsyncClient,
        default_priority: Literal["high", "medium", "low"] = "medium",
    ) -> tuple[bool, CompanyConfig | None, int]:
        """Return (is_valid, CompanyConfig, live_job_count)."""
        ats = candidate.ats
        token = candidate.board_token
        count = 0
        valid = False
        has_target_presence = False

        try:
            if ats == "greenhouse":
                resp = await client.get(
                    f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs"
                )
                data = resp.json() if resp.status_code == 200 else {}
                if isinstance(data, dict) and isinstance(data.get("jobs"), list):
                    jobs = data["jobs"]
                    count = len(jobs)
                    has_target_presence = _has_india_or_remote_presence(jobs)
                    valid = True
            elif ats == "lever":
                resp = await client.get(
                    f"https://api.lever.co/v0/postings/{token}?mode=json"
                )
                data = resp.json() if resp.status_code == 200 else None
                if isinstance(data, list):
                    count = len(data)
                    has_target_presence = _has_india_or_remote_presence(data)
                    valid = True
            elif ats == "ashby":
                resp = await client.get(
                    f"https://api.ashbyhq.com/posting-api/job-board/{token}"
                )
                data = resp.json() if resp.status_code == 200 else {}
                if isinstance(data, dict) and isinstance(data.get("jobs"), list):
                    jobs = data["jobs"]
                    count = len(jobs)
                    has_target_presence = _has_india_or_remote_presence(jobs)
                    valid = True
            elif ats == "smartrecruiters":
                resp = await client.get(
                    f"https://api.smartrecruiters.com/v1/companies/{token}/postings?limit=25"
                )
                data = resp.json() if resp.status_code == 200 else {}
                if isinstance(data, dict) and isinstance(data.get("content"), list):
                    items = data["content"]
                    count = int(data.get("totalFound") or len(items))
                    has_target_presence = _has_india_or_remote_presence(items)
                    valid = True
            elif ats == "recruitee":
                resp = await client.get(f"https://{token}.recruitee.com/api/offers/")
                data = resp.json() if resp.status_code == 200 else {}
                if isinstance(data, dict) and isinstance(data.get("offers"), list):
                    offers = data["offers"]
                    count = len(offers)
                    has_target_presence = _has_india_or_remote_presence(offers)
                    valid = True
            elif ats == "workable":
                resp = await client.get(
                    f"https://apply.workable.com/api/v1/widget/accounts/{token}"
                )
                data = resp.json() if resp.status_code == 200 else {}
                if isinstance(data, dict) and isinstance(data.get("jobs"), list):
                    jobs = data["jobs"]
                    count = len(jobs)
                    has_target_presence = _has_india_or_remote_presence(jobs)
                    valid = True
            elif ats == "rippling":
                resp = await client.get(
                    f"https://api.rippling.com/platform/api/ats/v1/board/{token}/jobs"
                )
                data = resp.json() if resp.status_code == 200 else None
                if isinstance(data, list):
                    count = len(data)
                    has_target_presence = _has_india_or_remote_presence(data)
                    valid = True
            elif ats == "dover":
                resp = await client.get(
                    f"https://app.dover.com/api/v1/careers-page/{token}/jobs"
                )
                data = resp.json() if resp.status_code == 200 else None
                items = (
                    data
                    if isinstance(data, list)
                    else (data.get("results") or data.get("jobs") or [])
                    if isinstance(data, dict)
                    else []
                )
                if items or resp.status_code == 200:
                    count = len(items)
                    has_target_presence = _has_india_or_remote_presence(items)
                    valid = True
            elif ats == "teamtailor":
                resp = await client.get(f"https://{token}.teamtailor.com/jobs.rss")
                if resp.status_code == 200 and "<item>" in resp.text.lower():
                    count = resp.text.lower().count("<item>")
                    low_rss = resp.text.lower()
                    has_target_presence = any(h in low_rss for h in _INDIA_OR_GLOBAL_REMOTE_HINTS)
                    valid = True
            elif ats == "workday":
                subdomain = candidate.workday_subdomain or "wd5"
                site = candidate.workday_site or "External"
                resp = await client.post(
                    f"https://{token}.{subdomain}.myworkdayjobs.com/wday/cxs/{token}/{site}/jobs",
                    json={"appliedFacets": {}, "limit": 5, "offset": 0, "searchText": ""},
                )
                data = resp.json() if resp.status_code == 200 else {}
                if isinstance(data, dict) and isinstance(data.get("jobPostings"), list):
                    count = int(data.get("total") or len(data["jobPostings"]))
                    valid = True
            elif ats in {"zohorecruit", "pyjamahr", "darwinbox"}:
                portal_defaults = {
                    "zohorecruit": f"https://{token}.zohorecruit.com/jobs/Careers",
                    "pyjamahr": f"https://app.pyjamahr.com/careers/{token}",
                    "darwinbox": f"https://{token}.darwinbox.in/ms/candidate/careers",
                }
                probe_target = (
                    portal_defaults[ats]
                    if candidate.detected_by == "slug_probe"
                    else candidate.career_url
                )
                resp = await client.get(probe_target, follow_redirects=True)
                if resp.status_code == 200 and len(resp.text) > 200:
                    resolved_url = str(resp.url)
                    dummy = CompanyConfig(
                        company=company_name,
                        website=website,
                        ats=ats,
                        board_token=token,
                        career_url=resolved_url,
                    )
                    parsed = extract_jobs_from_html(
                        resp.text,
                        base_url=resolved_url,
                        company=dummy,
                        source_name=ats,
                    )
                    count = len(parsed)
                    if count > 0:
                        candidate.career_url = resolved_url
                        valid = True
                        has_target_presence = ats in {"darwinbox", "pyjamahr", "zohorecruit"}
        except Exception as exc:
            logger.debug("Endpoint validation failed for %s (%s): %s", ats, token, exc)
            return False, None, 0

        if not valid:
            return False, None, 0

        priority = "high" if (has_target_presence or default_priority == "high") else default_priority
        config = CompanyConfig(
            company=company_name,
            website=website,
            ats=ats,
            board_token=token,
            enabled=True,
            priority=priority,
            check_interval_seconds=300 if priority == "high" else 900,
            career_url=candidate.career_url,
            workday_subdomain=candidate.workday_subdomain,
            workday_site=candidate.workday_site,
        )
        return True, config, count
