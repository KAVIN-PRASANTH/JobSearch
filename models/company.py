"""Company configuration schema."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


ATSPlatform = Literal[
    "greenhouse",
    "lever",
    "ashby",
    "smartrecruiters",
    "recruitee",
    "workable",
    "workday",
    "rippling",
    "zohorecruit",
    "pyjamahr",
    "darwinbox",
    "dover",
    "teamtailor",
    "custom",
]


class CompanyConfig(BaseModel):
    """Verified company ATS or career website configuration entry."""

    company: str
    website: str | None = None
    ats: ATSPlatform
    board_token: str
    enabled: bool = True
    priority: Literal["high", "medium", "low"] = "medium"
    check_interval_seconds: int = Field(default=300, ge=30)
    career_url: str | None = None
    workday_subdomain: str | None = None
    workday_site: str | None = None
    custom_mode: Literal["html", "browser"] = "html"
    custom_selectors: dict[str, str] | None = None
