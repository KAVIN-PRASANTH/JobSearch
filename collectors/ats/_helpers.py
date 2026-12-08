"""Shared helpers for selective ATS detail fetching without duplicate HTTP work."""

from __future__ import annotations

import re

_SENIOR_SKIP_PATTERN = re.compile(
    r"(?:\b(?:senior|sr\.?|staff|principal|lead|manager|director|vp|vice president|head of|architect|distinguished|fellow|engineering leader|hackathon)\b"
    r"|\b(?:sde|mts|swe)[-\s]*(?:ii|iii|iv|v|2|3|4|5)\b"
    r"|\b(?:engineer|developer|scientist|analyst|programmer|researcher|specialist|consultant)\b[\s,\-\(\[]*(?:ii|iii|iv|v|2|3|4|5|4a)\b(?!\s*(?:years?|yrs?|[-–—]|to\b))"
    r"|(?<!\w)(?:p[3-6]|l[5-8])(?!\w))",
    re.IGNORECASE,
)


def should_fetch_job_detail(
    *,
    job_id: str,
    title: str,
    location: str | None,
    fetch_all_details: bool,
    detail_location_keywords: list[str] | None,
    detail_count: int,
    max_detail_fetches: int,
    known_external_ids: set[str] | None = None,
) -> bool:
    """Return True only when detail fetch is genuinely needed and within budget.

    Skips jobs whose external_id has already been seen in prior cycles or whose
    title clearly indicates a senior/leadership role outside candidate eligibility.
    """
    if known_external_ids and job_id in known_external_ids:
        return False
    if _SENIOR_SKIP_PATTERN.search(title or ""):
        return False
    if fetch_all_details:
        return detail_count < max_detail_fetches or max_detail_fetches <= 0
    if not detail_location_keywords or not location:
        return False
    if detail_count >= max_detail_fetches:
        return False
    loc_lower = location.lower()
    return any(kw in loc_lower for kw in detail_location_keywords)

