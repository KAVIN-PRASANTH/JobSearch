"""Job description analyzer and AI-assisted ATS classification helper."""

from __future__ import annotations

import logging
from pathlib import Path

from pydantic import BaseModel, Field

from ai.nvidia_client import NvidiaAIClient
from discovery.ats_detector import ATSDetectionResult
from models.job import JobRecord


logger = logging.getLogger("job_hunter.ai.job_analyzer")
_PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"


class JobRequirementsSummary(BaseModel):
    """Structured extraction of key requirements from a job description."""

    required_skills: list[str] = Field(default_factory=list)
    nice_to_have_skills: list[str] = Field(default_factory=list)
    mandatory_constraints: list[str] = Field(default_factory=list)
    key_responsibilities: list[str] = Field(default_factory=list)


class _ATSClassificationPayload(BaseModel):
    ats: str
    board_token: str | None = None


class JobAnalyzer:
    """Extracts structured requirements and assists ATS identification via NVIDIA AI."""

    def __init__(self, nvidia_client: NvidiaAIClient) -> None:
        self.nvidia_client = nvidia_client

    @staticmethod
    def build_job_digest(
        job: JobRecord, max_description_chars: int | None = None
    ) -> str:
        """Create a factual prompt payload keeping the full JD unless explicitly capped."""
        raw_desc = (job.description or "").strip()
        desc = (
            raw_desc[:max_description_chars]
            if max_description_chars is not None and max_description_chars > 0
            else raw_desc
        )
        exp_str = "Unspecified"
        if job.experience_min is not None and job.experience_max is not None:
            exp_str = f"{job.experience_min}-{job.experience_max} years"
        elif job.experience_min is not None:
            exp_str = f"{job.experience_min}+ years"

        return (
            f"Title: {job.title}\n"
            f"Company: {job.company}\n"
            f"Location: {job.location or 'Unspecified'}\n"
            f"Work Mode: {job.work_mode or 'Unspecified'}\n"
            f"Employment Type: {job.employment_type or 'Unspecified'}\n"
            f"Explicit Experience: {exp_str}\n"
            f"Detected Skills: {', '.join(job.skills) if job.skills else 'None'}\n"
            f"Source: {job.source}\n\n"
            f"Description:\n{desc}"
        )

    async def extract_requirements(self, job: JobRecord) -> JobRequirementsSummary:
        """Extract structured requirements from a job description via NVIDIA."""
        digest = self.build_job_digest(job)
        return await self.nvidia_client.complete_json(
            system_prompt=(
                "Extract factual job requirements from the posting. Return ONLY JSON with keys: "
                "required_skills, nice_to_have_skills, mandatory_constraints, key_responsibilities."
            ),
            user_prompt=digest,
            response_model=JobRequirementsSummary,
            temperature=0.0,
            max_tokens=900,
        )

    async def detect_ats_from_html(
        self, career_url: str, html_snippet: str
    ) -> ATSDetectionResult | None:
        """Assist Company Discovery Engine when regex patterns miss an ATS."""
        if not self.nvidia_client.is_configured:
            return None
        prompt = (_PROMPTS_DIR / "ats_detection.txt").read_text(encoding="utf-8")
        try:
            res = await self.nvidia_client.complete_json(
                system_prompt=prompt,
                user_prompt=f"Career URL: {career_url}\nHTML:\n{html_snippet[:5000]}",
                response_model=_ATSClassificationPayload,
                temperature=0.0,
                max_tokens=200,
            )
            allowed = {
                "greenhouse",
                "lever",
                "ashby",
                "smartrecruiters",
                "recruitee",
                "workable",
                "workday",
            }
            if res.ats in allowed and res.board_token:
                return ATSDetectionResult(
                    ats=res.ats,  # type: ignore[arg-type]
                    board_token=res.board_token.strip(),
                    career_url=career_url,
                    detected_by="nvidia_ai",
                )
        except Exception as exc:
            logger.debug("AI ATS detection fallback failed for %s: %s", career_url, exc)
        return None

