"""NVIDIA AI intelligence package."""

from ai.eligibility_checker import EligibilityAssessment, EligibilityChecker
from ai.job_analyzer import JobAnalyzer, JobRequirementsSummary
from ai.job_matcher import (
    EvaluationBatchResult,
    JobMatcher,
    classify_priority,
    compute_weighted_score,
)
from ai.nvidia_client import NvidiaAIClient, NvidiaAIConfigError, NvidiaResponseError
from ai.resume_parser import ResumeParser, extract_text_from_pdf, redact_pii

__all__ = [
    "EligibilityAssessment",
    "EligibilityChecker",
    "EvaluationBatchResult",
    "JobAnalyzer",
    "JobMatcher",
    "JobRequirementsSummary",
    "NvidiaAIClient",
    "NvidiaAIConfigError",
    "NvidiaResponseError",
    "ResumeParser",
    "classify_priority",
    "compute_weighted_score",
    "extract_text_from_pdf",
    "redact_pii",
]

