"""Eligibility verification combining deterministic checks and AI results."""

from __future__ import annotations

from dataclasses import dataclass, field

from models.candidate import CandidateProfile
from models.evaluation import AIEvaluationResult
from models.job import JobRecord
from models.preferences import SearchPreferences


@dataclass
class EligibilityAssessment:
    """Summary of mandatory eligibility rules."""

    eligible: bool
    blockers: list[str] = field(default_factory=list)
    uncertainties: list[str] = field(default_factory=list)


class EligibilityChecker:
    """Checks hard eligibility criteria against candidate profile & preferences."""

    def precheck(
        self,
        job: JobRecord,
        profile: CandidateProfile,
        preferences: SearchPreferences,
    ) -> EligibilityAssessment:
        blockers: list[str] = []
        uncertainties: list[str] = []

        max_allowed = preferences.experience_max_years
        if job.experience_min is not None and job.experience_min > max_allowed:
            blockers.append(
                f"Requires {job.experience_min}+ yrs experience (candidate has {profile.total_experience_years} yrs)"
            )
        elif job.experience_min is None and job.experience_max is None:
            uncertainties.append("Years of experience not explicitly stated")

        if job.salary is None:
            uncertainties.append("Compensation not disclosed")

        return EligibilityAssessment(
            eligible=len(blockers) == 0,
            blockers=blockers,
            uncertainties=uncertainties,
        )

    @staticmethod
    def reconcile_with_ai(
        precheck: EligibilityAssessment,
        ai_result: AIEvaluationResult,
    ) -> AIEvaluationResult:
        """Ensure hard deterministic or AI-detected blockers prevent accidental APPLY/REVIEW."""
        if (
            not precheck.eligible
            or not ai_result.experience_match
            or not ai_result.mandatory_requirements_met
        ):
            combined_uncertainties = list(
                dict.fromkeys([*ai_result.uncertainties, *precheck.uncertainties])
            )
            return ai_result.model_copy(
                update={
                    "eligible": False,
                    "mandatory_requirements_met": False,
                    "uncertainties": combined_uncertainties,
                    "recommendation": "SKIP",
                }
            )
        return ai_result

