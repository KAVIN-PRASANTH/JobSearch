"""NVIDIA AI job matching, weighted scoring, and batch evaluation orchestration."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from ai.eligibility_checker import EligibilityChecker
from ai.job_analyzer import JobAnalyzer
from ai.nvidia_client import NvidiaAIClient
from models.candidate import CandidateProfile
from models.evaluation import AIEvaluationResult, EvaluatedJobRecord, PriorityLevel
from models.job import JobRecord
from models.preferences import ScoringWeights, SearchPreferences


logger = logging.getLogger("job_hunter.ai.job_matcher")
_PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"


def classify_priority(score: int) -> PriorityLevel:
    """Map numeric compatibility score (0-100) to priority band (Section 8)."""
    if score >= 90:
        return "excellent"
    if score >= 80:
        return "high"
    if score >= 65:
        return "medium"
    if score >= 50:
        return "low"
    return "poor"


def compute_weighted_score(
    result: AIEvaluationResult, weights: ScoringWeights
) -> int:
    """Recompute match_score from normalized weights if score_breakdown is supplied."""
    if result.score_breakdown is None:
        return result.match_score
    norm = weights.normalized()
    bd = result.score_breakdown
    weighted = (
        bd.technical_skills * norm["technical_skills"]
        + bd.experience * norm["experience"]
        + bd.role_relevance * norm["role_relevance"]
        + bd.location * norm["location"]
        + bd.education * norm["education"]
    )
    return max(0, min(100, round(weighted)))


@dataclass
class EvaluationBatchResult:
    """Outcome of evaluating candidate jobs via NVIDIA API."""

    evaluated: list[EvaluatedJobRecord] = field(default_factory=list)
    failed_jobs: list[JobRecord] = field(default_factory=list)


class JobMatcher:
    """Evaluates jobs against CandidateProfile using NVIDIA API + weighted scoring."""

    def __init__(
        self,
        *,
        nvidia_client: NvidiaAIClient,
        eligibility_checker: EligibilityChecker | None = None,
    ) -> None:
        self.nvidia_client = nvidia_client
        self.eligibility_checker = eligibility_checker or EligibilityChecker()

    async def evaluate_job(
        self,
        *,
        job: JobRecord,
        profile: CandidateProfile,
        preferences: SearchPreferences,
        region: Literal["india", "abroad"] = "india",
    ) -> EvaluatedJobRecord:
        """Evaluate a single job and validate with Pydantic + weighted scoring."""
        precheck = self.eligibility_checker.precheck(job, profile, preferences)
        if (
            not precheck.eligible
            and not (job.description or "").strip()
            and not job.skills
        ):
            return EvaluatedJobRecord(
                job_id=job.job_id,
                title=job.title,
                company=job.company,
                location=job.location,
                source=job.source,
                job_url=job.job_url,
                apply_url=job.apply_url,
                evaluation=AIEvaluationResult(
                    eligible=False,
                    match_score=0,
                    priority="poor",
                    experience_match=False,
                    matched_skills=[],
                    missing_skills=[],
                    mandatory_requirements_met=False,
                    uncertainties=precheck.uncertainties or ["Description missing"],
                    reason="; ".join(precheck.blockers) or "Missing job description.",
                    recommendation="SKIP",
                ),
                evaluated_at=datetime.now(timezone.utc),
            )
        weights = preferences.scoring_weights
        norm_pct = {k: round(v * 100) for k, v in weights.normalized().items()}

        prompt_template = (_PROMPTS_DIR / "job_evaluation.txt").read_text(
            encoding="utf-8"
        )
        system_prompt = (
            prompt_template.replace("{w_skills}", str(norm_pct["technical_skills"]))
            .replace("{w_exp}", str(norm_pct["experience"]))
            .replace("{w_role}", str(norm_pct["role_relevance"]))
            .replace("{w_loc}", str(norm_pct["location"]))
            .replace("{w_edu}", str(norm_pct["education"]))
        )

        is_abroad = region == "abroad"
        merged_roles = list(
            dict.fromkeys([*profile.target_roles, *preferences.target_roles])
        )
        india_locations = list(
            dict.fromkeys(
                [
                    "Bengaluru / Bangalore (KA, India, Karnataka)",
                    "Chennai / Coimbatore / Tamil Nadu (TN, India)",
                    *preferences.primary_locations,
                    *preferences.additional_locations,
                ]
            )
        )
        effective_profile = profile.model_copy(
            update={
                "target_roles": merged_roles,
                "preferred_locations": (
                    [
                        "Global Remote",
                        "International (Open to Relocation / Visa Sponsorship)",
                    ]
                    if is_abroad
                    else india_locations
                ),
            }
        )
        profile_json = json.dumps(
            effective_profile.model_dump(mode="json", exclude={"metadata", "source_resume"}),
            ensure_ascii=False,
        )
        exp_rule = (
            f"Candidate has {profile.total_experience_years} yrs; eligible if minimum required experience <= "
            f"{preferences.experience_max_years} yrs (including 0-2, 1-2, 1+, 2+, 2-5). Reject ONLY if min > "
            f"{preferences.experience_max_years} yrs."
        )
        prefs_payload = (
            {
                "search_region": "abroad",
                "experience_preferred_years": f"{preferences.experience_min_years}-{preferences.preferred_experience_max_years}",
                "experience_max_years": preferences.experience_max_years,
                "experience_rule": exp_rule,
                "preferred_locations": ["Global Remote", "International"],
                "target_roles": merged_roles,
            }
            if is_abroad
            else {
                "search_region": "india",
                "experience_preferred_years": f"{preferences.experience_min_years}-{preferences.preferred_experience_max_years}",
                "experience_max_years": preferences.experience_max_years,
                "experience_rule": exp_rule,
                "accepted_work_modes": ["Onsite", "Hybrid", "Remote"],
                "primary_locations": preferences.primary_locations,
                "additional_locations": preferences.additional_locations,
                "location_policy": (
                    "All listed locations including Bengaluru / Bangalore / Karnataka / KA, India and "
                    "Chennai / Coimbatore / Tamil Nadu / TN, India are valid for Onsite, Hybrid, and Remote work. "
                    "Never reject an Onsite/In-person job in Bengaluru or Tamil Nadu."
                ),
                "expected_salary_lpa": f"{preferences.expected_salary_lpa_min}-{preferences.expected_salary_lpa_max}",
                "target_roles": merged_roles,
            }
        )
        prefs_json = json.dumps(prefs_payload, ensure_ascii=False)
        job_digest = JobAnalyzer.build_job_digest(job)

        user_prompt = (
            f"Candidate Profile (PII-redacted):\n{profile_json}\n\n"
            f"Candidate Preferences:\n{prefs_json}\n\n"
            f"Job Posting:\n{job_digest}"
        )

        raw_eval = await self.nvidia_client.complete_json(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_model=AIEvaluationResult,
            temperature=0.1,
            max_tokens=2048,
        )

        score = compute_weighted_score(raw_eval, weights)
        priority = classify_priority(score)
        reconciled = self.eligibility_checker.reconcile_with_ai(precheck, raw_eval)
        if not reconciled.eligible and reconciled.recommendation == "APPLY":
            rec = "REVIEW"
        elif score >= preferences.instant_alert_min_score and reconciled.eligible:
            rec = "APPLY"
        elif score >= preferences.daily_summary_min_score and reconciled.eligible:
            rec = "REVIEW"
        else:
            rec = "SKIP"

        final_eval = reconciled.model_copy(
            update={
                "match_score": score,
                "priority": priority,
                "recommendation": rec,
            }
        )

        return EvaluatedJobRecord(
            job_id=job.job_id,
            title=job.title,
            company=job.company,
            location=job.location,
            source=job.source,
            job_url=job.job_url,
            apply_url=job.apply_url,
            evaluation=final_eval,
            evaluated_at=datetime.now(timezone.utc),
        )

    async def evaluate_batch(
        self,
        *,
        jobs: list[JobRecord],
        profile: CandidateProfile,
        preferences: SearchPreferences,
        already_evaluated_ids: set[str] | None = None,
        max_concurrency: int = 4,
        region: Literal["india", "abroad"] = "india",
    ) -> EvaluationBatchResult:
        """Evaluate new jobs concurrently, queueing failures cleanly if API limits are reached."""
        result = EvaluationBatchResult()
        if not self.nvidia_client.is_configured:
            logger.info(
                "NVIDIA API key not set; queuing %d relevant job(s) in pending_ai.",
                len(jobs),
            )
            result.failed_jobs.extend(
                j for j in jobs if j.job_id not in (already_evaluated_ids or set())
            )
            return result

        seen_ids = set(already_evaluated_ids or set())
        pending: list[JobRecord] = []
        for job in jobs:
            if job.job_id not in seen_ids:
                seen_ids.add(job.job_id)
                pending.append(job)

        if not pending:
            return result

        sem = asyncio.Semaphore(max(1, max_concurrency))

        async def _eval_one(
            job: JobRecord,
        ) -> tuple[JobRecord, EvaluatedJobRecord | Exception]:
            async with sem:
                try:
                    ev = await self.evaluate_job(
                        job=job, profile=profile, preferences=preferences, region=region
                    )
                    return job, ev
                except Exception as exc:
                    return job, exc

        outcomes = await asyncio.gather(*(_eval_one(j) for j in pending))
        for job, outcome in outcomes:
            if isinstance(outcome, Exception):
                logger.warning(
                    "AI evaluation failed for %s (%s); queuing for retry: %s",
                    job.title,
                    job.company,
                    outcome,
                )
                result.failed_jobs.append(job)
            else:
                result.evaluated.append(outcome)

        return result
