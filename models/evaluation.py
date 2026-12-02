"""Pydantic schemas for AI job evaluation, WhatsApp notifications, and applications."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


PriorityLevel = Literal["excellent", "high", "medium", "low", "poor"]
RecommendationType = Literal["APPLY", "REVIEW", "SKIP"]
ApplicationStatus = Literal[
    "new",
    "saved",
    "drafted",
    "applied",
    "ignored",
    "interview",
    "rejected",
]


class ScoreBreakdown(BaseModel):
    """Normalized component scores contributing to match_score."""

    technical_skills: float = Field(default=0.0, ge=0, le=100)
    experience: float = Field(default=0.0, ge=0, le=100)
    role_relevance: float = Field(default=0.0, ge=0, le=100)
    location: float = Field(default=0.0, ge=0, le=100)
    education: float = Field(default=0.0, ge=0, le=100)


class AIEvaluationResult(BaseModel):
    """Validated NVIDIA AI evaluation output (Section 8)."""

    eligible: bool
    match_score: int = Field(ge=0, le=100)
    priority: PriorityLevel
    experience_match: bool
    matched_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    mandatory_requirements_met: bool
    uncertainties: list[str] = Field(default_factory=list)
    reason: str
    recommendation: RecommendationType
    score_breakdown: ScoreBreakdown | None = None


class EvaluatedJobRecord(BaseModel):
    """Persisted AI evaluation record keyed by job_id."""

    job_id: str
    title: str
    company: str
    location: str | None = None
    source: str
    job_url: str
    apply_url: str | None = None
    evaluation: AIEvaluationResult
    evaluated_at: datetime


class NotificationRecord(BaseModel):
    """Persisted WhatsApp notification log entry."""

    notification_id: str
    job_id: str
    channel: Literal["whatsapp"] = "whatsapp"
    provider: str
    kind: Literal["instant", "daily_summary", "command_reply"]
    status: Literal["sent", "failed", "queued"]
    recipient: str
    message_preview: str
    created_at: datetime
    sent_at: datetime | None = None
    error: str | None = None


class ApplicationAnswer(BaseModel):
    """Single generated application question & grounded answer."""

    question: str
    answer: str


class ApplicationDraft(BaseModel):
    """Prepared application package awaiting human review & submission."""

    job_id: str
    company: str
    title: str
    selected_resume: str | None = None
    cover_letter: str = ""
    answers: list[ApplicationAnswer] = Field(default_factory=list)
    generated_at: datetime


class ApplicationRecord(BaseModel):
    """Persisted user application tracking entry."""

    application_id: str
    job_id: str
    company: str
    title: str
    apply_url: str | None = None
    status: ApplicationStatus = "saved"
    visited_at: datetime | None = None
    selected_resume: str | None = None
    cover_letter: str | None = None
    answers: list[ApplicationAnswer] = Field(default_factory=list)
    notes: str | None = None
    updated_at: datetime

