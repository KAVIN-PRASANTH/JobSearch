"""Eligibility verification combining deterministic checks and AI results."""

from __future__ import annotations

from dataclasses import dataclass, field

from models.candidate import CandidateProfile
from models.evaluation import AIEvaluationResult
from models.job import JobRecord
from models.preferences import SearchPreferences
from processing.normalizer import JobNormalizer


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
        eff_min = job.experience_min
        eff_max = job.experience_max
        eff_pref_min = job.preferred_experience_min
        if job.description or job.title or job.job_url:
            ext_min, ext_max, ext_pref_min, _ = JobNormalizer.extract_experience_details(
                job.description or "",
                title=job.title or "",
                job_url=job.job_url or "",
            )
            if ext_min is not None and (eff_min is None or float(ext_min) > float(eff_min)):
                eff_min = ext_min
            if eff_max is None and ext_max is not None:
                eff_max = ext_max
            if eff_pref_min is None and ext_pref_min is not None:
                eff_pref_min = ext_pref_min

        if eff_min is None and eff_max is None and eff_pref_min is not None:
            eff_min = eff_pref_min

        if eff_min is not None and eff_min > max_allowed:
            blockers.append(
                f"Requires {eff_min}+ yrs experience (candidate has {profile.total_experience_years} yrs)"
            )
        elif eff_min is None and eff_max is None:
            uncertainties.append("Years of experience not explicitly stated")

        if (
            (job.source or "").strip().lower().startswith("jobspy_")
            and not (job.description or "").strip()
            and not job.skills
            and eff_min is None
        ):
            blockers.append(
                "Missing portal job description; cannot validate experience or skills"
            )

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

