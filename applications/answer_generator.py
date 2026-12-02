"""Generates grounded application answers strictly from verified candidate profile."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field

from ai.job_analyzer import JobAnalyzer
from ai.nvidia_client import NvidiaAIClient
from models.candidate import CandidateProfile
from models.evaluation import ApplicationAnswer
from models.job import JobRecord


_PROMPTS_DIR = Path(__file__).resolve().parent.parent / "ai" / "prompts"

DEFAULT_QUESTIONS = [
    "Why are you interested in this role and company?",
    "Describe a relevant Python or AI/LLM project or system you have built.",
    "What makes your background a good fit for these technical requirements?",
]


class _AnswersPayload(BaseModel):
    answers: list[ApplicationAnswer] = Field(default_factory=list)


class AnswerGenerator:
    """Drafts truthful application form answers using NVIDIA API + CandidateProfile."""

    def __init__(self, nvidia_client: NvidiaAIClient) -> None:
        self.nvidia_client = nvidia_client

    async def generate(
        self,
        *,
        job: JobRecord,
        profile: CandidateProfile,
        questions: list[str] | None = None,
    ) -> list[ApplicationAnswer]:
        target_questions = [q.strip() for q in (questions or DEFAULT_QUESTIONS) if q.strip()]
        system_prompt = (_PROMPTS_DIR / "application_answers.txt").read_text(
            encoding="utf-8"
        )
        profile_json = json.dumps(
            profile.model_dump(mode="json", exclude={"metadata", "source_resume"}),
            ensure_ascii=False,
        )
        job_digest = JobAnalyzer.build_job_digest(job, max_description_chars=3500)
        q_block = "\n".join(f"{idx}. {q}" for idx, q in enumerate(target_questions, 1))

        user_prompt = (
            f"Candidate Profile:\n{profile_json}\n\n"
            f"Job Posting:\n{job_digest}\n\n"
            f"Questions to answer:\n{q_block}\n\n"
            'Return JSON: {"answers": [{"question": "...", "answer": "..."}]}'
        )
        payload = await self.nvidia_client.complete_json(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_model=_AnswersPayload,
            temperature=0.2,
            max_tokens=1400,
        )
        return payload.answers

