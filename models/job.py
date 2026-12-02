"""Unified job schemas for raw collected jobs and normalized records."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class RawJob(BaseModel):
    """Unnormalized job payload emitted by any collector."""

    external_id: str
    title: str
    company: str
    location: str | None = None
    work_mode: str | None = None
    employment_type: str | None = None
    description: str | None = None
    skills: list[str] = Field(default_factory=list)
    salary: dict[str, Any] | str | None = None
    experience_min: float | None = None
    experience_max: float | None = None
    preferred_experience_min: float | None = None
    preferred_experience_max: float | None = None
    source: str
    job_url: str
    apply_url: str | None = None
    posted_at: str | datetime | None = None
    updated_at: str | datetime | None = None
    requisition_id: str | None = None
    department: str | None = None
    search_query: str | None = None
    is_official_source: bool = False
    raw_payload: dict[str, Any] | None = None


class JobRecord(BaseModel):
    """Unified normalized job schema with separated publication/update/seen timestamps."""

    job_id: str
    external_id: str
    title: str
    company: str
    location: str | None = None
    work_mode: Literal["Remote", "Hybrid", "Onsite"] | None = None
    employment_type: (
        Literal["Full-time", "Part-time", "Contract", "Internship", "Temporary"]
        | None
    ) = None
    description: str = ""
    experience_min: int | float | None = None
    experience_max: int | float | None = None
    preferred_experience_min: int | float | None = None
    preferred_experience_max: int | float | None = None
    skills: list[str] = Field(default_factory=list)
    salary: dict[str, Any] | str | None = None
    source: str
    job_url: str
    apply_url: str | None = None
    posted_at: datetime | None = None
    updated_at: datetime | None = None
    first_seen_at: datetime
    last_seen_at: datetime
    date_confidence: Literal["posted_at", "baseline_new_id", "unknown"] = "unknown"
    is_newly_discovered_id: bool = False
    status: Literal["active", "closed", "unknown"] = "active"
    requisition_id: str | None = None
    search_query: str | None = None


class RelevantJobRecord(BaseModel):
    """Job record that passed rule-based filtering along with match metadata."""

    job: JobRecord
    matched_reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
