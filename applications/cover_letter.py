"""Generates concise, truthful cover letters grounded in verified CandidateProfile."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from ai.job_analyzer import JobAnalyzer
from ai.nvidia_client import NvidiaAIClient
from models.candidate import CandidateProfile
from models.job import JobRecord


_PROMPTS_DIR = Path(__file__).resolve().parent.parent / "ai" / "prompts"


class _CoverLetterPayload(BaseModel):
    cover_letter: str


class CoverLetterGenerator:
    """Creates tailored cover letters strictly grounded in verified resume facts."""

    def __init__(self, nvidia_client: NvidiaAIClient) -> None:
        self.nvidia_client = nvidia_client

    async def generate(
        self,
        *,
        job: JobRecord,
        profile: CandidateProfile,
    ) -> str:
        system_prompt = (_PROMPTS_DIR / "application_answers.txt").read_text(
            encoding="utf-8"
        )
        profile_json = json.dumps(
            profile.model_dump(mode="json", exclude={"metadata", "source_resume"}),
            ensure_ascii=False,
        )
        job_digest = JobAnalyzer.build_job_digest(job, max_description_chars=3500)

        user_prompt = (
            f"Candidate Profile:\n{profile_json}\n\n"
            f"Job Posting:\n{job_digest}\n\n"
            "Write a concise, genuine 3-paragraph cover letter tailored to this role.\n"
            'Return JSON: {"cover_letter": "..."}'
        )
        payload = await self.nvidia_client.complete_json(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_model=_CoverLetterPayload,
            temperature=0.2,
            max_tokens=900,
        )
        return payload.cover_letter.strip()

