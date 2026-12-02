"""Pydantic schemas for extracted PII-redacted candidate profiles."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class WorkExperience(BaseModel):
    """Structured work experience entry."""

    role: str
    company: str
    duration: str | None = None
    highlights: list[str] = Field(default_factory=list)


class ProjectEntry(BaseModel):
    """Structured technical project entry."""

    name: str
    description: str | None = None
    tech_stack: list[str] = Field(default_factory=list)


class EducationEntry(BaseModel):
    """Structured education entry."""

    degree: str
    institution: str | None = None
    graduation_year: str | None = None


class CandidateProfile(BaseModel):
    """Structured candidate resume profile with personal contact PII removed."""

    headline: str = ""
    summary: str = ""
    total_experience_years: float = 0.0
    skills: list[str] = Field(default_factory=list)
    domains: list[str] = Field(default_factory=list)
    target_roles: list[str] = Field(default_factory=list)
    preferred_locations: list[str] = Field(default_factory=list)
    education: list[EducationEntry] = Field(default_factory=list)
    experience: list[WorkExperience] = Field(default_factory=list)
    projects: list[ProjectEntry] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
    pii_redacted: bool = True
    source_resume: str | None = None
    extracted_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

