"""Pydantic data models for Job Hunter."""

from models.candidate import (
    CandidateProfile,
    EducationEntry,
    ProjectEntry,
    WorkExperience,
)
from models.company import ATSPlatform, CompanyConfig
from models.evaluation import (
    AIEvaluationResult,
    ApplicationAnswer,
    ApplicationDraft,
    ApplicationRecord,
    ApplicationStatus,
    EvaluatedJobRecord,
    NotificationRecord,
    ScoreBreakdown,
)
from models.job import JobRecord, RawJob, RelevantJobRecord
from models.preferences import (
    AggregatorsSourceSettings,
    ATSSourceSettings,
    DiscoverySettings,
    EmailAlertsSettings,
    FilterDecision,
    JobSpySourceSettings,
    SchedulerSettings,
    ScoringWeights,
    SearchPreferences,
    SourcesConfig,
    WhatsAppSettings,
)

__all__ = [
    "AIEvaluationResult",
    "ATSSourceSettings",
    "ATSPlatform",
    "AggregatorsSourceSettings",
    "ApplicationAnswer",
    "ApplicationDraft",
    "ApplicationRecord",
    "ApplicationStatus",
    "CandidateProfile",
    "CompanyConfig",
    "DiscoverySettings",
    "EducationEntry",
    "EmailAlertsSettings",
    "EvaluatedJobRecord",
    "FilterDecision",
    "JobRecord",
    "JobSpySourceSettings",
    "NotificationRecord",
    "ProjectEntry",
    "RawJob",
    "RelevantJobRecord",
    "SchedulerSettings",
    "ScoreBreakdown",
    "ScoringWeights",
    "SearchPreferences",
    "SourcesConfig",
    "WhatsAppSettings",
    "WorkExperience",
]
