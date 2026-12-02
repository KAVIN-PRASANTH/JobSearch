"""Detect ATS platform and board token from career page URLs and HTML."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Awaitable, Callable
from urllib.parse import urlparse

from models.company import ATSPlatform


@dataclass
class ATSDetectionResult:
    """Candidate ATS detection output awaiting Python endpoint validation."""

    ats: ATSPlatform
    board_token: str
    career_url: str
    workday_subdomain: str | None = None
    workday_site: str | None = None
    detected_by: str = "pattern"


_PATTERNS: list[tuple[ATSPlatform, re.Pattern[str]]] = [
    (
        "greenhouse",
        re.compile(
            r"https?://(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([a-zA-Z0-9_-]+)",
            re.IGNORECASE,
        ),
    ),
    (
        "greenhouse",
        re.compile(
            r"https?://boards-api\.greenhouse\.io/v1/boards/([a-zA-Z0-9_-]+)",
            re.IGNORECASE,
        ),
    ),
    (
        "lever",
        re.compile(
            r"https?://(?:jobs|api)\.lever\.co/(?:v0/postings/)?([a-zA-Z0-9_.-]+)",
            re.IGNORECASE,
        ),
    ),
    (
        "ashby",
        re.compile(
            r"https?://jobs\.ashbyhq\.com/([a-zA-Z0-9_.-]+)",
            re.IGNORECASE,
        ),
    ),
    (
        "smartrecruiters",
        re.compile(
            r"https?://(?:jobs|careers)\.smartrecruiters\.com/([a-zA-Z0-9_.-]+)",
            re.IGNORECASE,
        ),
    ),
    (
        "recruitee",
        re.compile(
            r"https?://([a-zA-Z0-9_-]+)\.recruitee\.com",
            re.IGNORECASE,
        ),
    ),
    (
        "workable",
        re.compile(
            r"https?://apply\.workable\.com/(?:api/v1/widget/accounts/)?([a-zA-Z0-9_-]+)",
            re.IGNORECASE,
        ),
    ),
    (
        "rippling",
        re.compile(
            r"https?://(?:ats|api)\.rippling\.com/(?:platform/api/ats/v1/board/)?([a-zA-Z0-9_.-]+)",
            re.IGNORECASE,
        ),
    ),
    (
        "zohorecruit",
        re.compile(
            r"https?://([a-zA-Z0-9_-]+)\.zohorecruit\.(?:com|in|eu)",
            re.IGNORECASE,
        ),
    ),
    (
        "pyjamahr",
        re.compile(
            r"https?://app\.pyjamahr\.com/careers/([a-zA-Z0-9_-]+)",
            re.IGNORECASE,
        ),
    ),
    (
        "pyjamahr",
        re.compile(
            r"https?://([a-zA-Z0-9_-]+)\.pyjamahr\.com",
            re.IGNORECASE,
        ),
    ),
    (
        "darwinbox",
        re.compile(
            r"https?://([a-zA-Z0-9_-]+)\.darwinbox\.in",
            re.IGNORECASE,
        ),
    ),
    (
        "dover",
        re.compile(
            r"https?://app\.dover\.(?:com|io)/(?:apply|jobs|api/v1/careers-page)/([a-zA-Z0-9_-]+)",
            re.IGNORECASE,
        ),
    ),
    (
        "teamtailor",
        re.compile(
            r"https?://([a-zA-Z0-9_-]+)\.teamtailor\.com",
            re.IGNORECASE,
        ),
    ),
]

_INVALID_TOKENS = {
    "embed",
    "v1",
    "v0",
    "api",
    "jobs",
    "app",
    "www",
    "ats",
    "careers",
    "platform",
    "candidate",
    "recruit",
    "portal",
}

_WORKDAY_RE = re.compile(
    r"https?://([a-zA-Z0-9_-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([a-zA-Z0-9_-]+)",
    re.IGNORECASE,
)


class ATSDetector:
    """Detects candidate ATS platform and token deterministically (with optional AI hint)."""

    def __init__(
        self,
        ai_classifier: Callable[[str, str], Awaitable[ATSDetectionResult | None]] | None = None,
    ) -> None:
        self.ai_classifier = ai_classifier

    async def detect(
        self, career_url: str, html_text: str | None = None
    ) -> ATSDetectionResult | None:
        """Inspect career_url + HTML content to extract candidate ATS & board_token."""
        corpus = f"{career_url}\n{html_text or ''}"

        wd_match = _WORKDAY_RE.search(corpus)
        if wd_match:
            return ATSDetectionResult(
                ats="workday",
                board_token=wd_match.group(1),
                workday_subdomain=wd_match.group(2),
                workday_site=wd_match.group(3),
                career_url=wd_match.group(0),
                detected_by="pattern",
            )

        for ats, pattern in _PATTERNS:
            match = pattern.search(corpus)
            if match:
                token = match.group(1).strip("/").split("?")[0]
                if token and token.lower() not in _INVALID_TOKENS:
                    return ATSDetectionResult(
                        ats=ats,
                        board_token=token,
                        career_url=career_url,
                        detected_by="pattern",
                    )

        # Fallback: infer slug from domain if common ATS tokens match later, or call AI helper.
        if self.ai_classifier is not None and html_text:
            ai_hint = await self.ai_classifier(career_url, html_text[:6000])
            if ai_hint is not None:
                return ai_hint

        return None

    @staticmethod
    def infer_company_name(website_url: str) -> str:
        """Derive a readable company name from domain when not explicitly supplied."""
        host = urlparse(website_url).netloc.lower()
        host = host.removeprefix("www.")
        root = host.split(".")[0]
        return root.replace("-", " ").title() or host

