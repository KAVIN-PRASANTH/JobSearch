"""Unit tests for NVIDIA AI client, PII redaction, JobMatcher, and Application Assistant."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from ai.job_matcher import JobMatcher, classify_priority, compute_weighted_score
from ai.nvidia_client import NvidiaAIConfigError
from ai.resume_parser import redact_pii
from applications.answer_generator import AnswerGenerator
from applications.cover_letter import CoverLetterGenerator
from models.candidate import CandidateProfile
from models.evaluation import AIEvaluationResult, ScoreBreakdown
from models.job import JobRecord
from models.preferences import ScoringWeights, SearchPreferences


def test_redact_pii_removes_emails_and_phone_numbers() -> None:
    raw = "Kavin Prasanth | Email: kavin.dev@example.com | Mobile: +91 98765 43210 | Python Developer"
    redacted = redact_pii(raw)
    assert "kavin.dev@example.com" not in redacted
    assert "98765 43210" not in redacted
    assert "[REDACTED_EMAIL]" in redacted
    assert "[REDACTED_PHONE]" in redacted
    assert "Python Developer" in redacted


def test_weighted_scoring_and_priority_classification() -> None:
    ev = AIEvaluationResult(
        eligible=True,
        match_score=50,
        priority="low",
        experience_match=True,
        matched_skills=["Python", "FastAPI"],
        missing_skills=["LangGraph"],
        mandatory_requirements_met=True,
        reason="Strong fit",
        recommendation="APPLY",
        score_breakdown=ScoreBreakdown(
            technical_skills=90,
            experience=85,
            role_relevance=95,
            location=100,
            education=80,
        ),
    )
    score = compute_weighted_score(ev, ScoringWeights())
    # 90*0.40 + 85*0.25 + 95*0.20 + 100*0.10 + 80*0.05 = 36 + 21.25 + 19 + 10 + 4 = 90.25 -> 90
    assert score == 90
    assert classify_priority(score) == "excellent"
    assert classify_priority(82) == "high"
    assert classify_priority(70) == "medium"
    assert classify_priority(55) == "low"
    assert classify_priority(40) == "poor"


@pytest.mark.asyncio
async def test_job_matcher_and_application_generators_with_stub_ai() -> None:
    class StubNvidiaClient:
        is_configured = True

        async def complete_json(self, *, response_model, **_kwargs):
            if response_model is AIEvaluationResult:
                return AIEvaluationResult(
                    eligible=True,
                    match_score=88,
                    priority="high",
                    experience_match=True,
                    matched_skills=["Python", "FastAPI"],
                    missing_skills=["LangGraph"],
                    mandatory_requirements_met=True,
                    uncertainties=[],
                    reason="Strong Python/AI overlap.",
                    recommendation="APPLY",
                    score_breakdown=ScoreBreakdown(
                        technical_skills=90,
                        experience=90,
                        role_relevance=90,
                        location=100,
                        education=80,
                    ),
                )
            if "answers" in response_model.model_fields:
                return response_model(
                    answers=[
                        {
                            "question": "Why this role?",
                            "answer": "Built production Python and FastAPI LLM services.",
                        }
                    ]
                )
            return response_model(cover_letter="Dear Hiring Team,\nExcited to apply.")

    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    job = JobRecord(
        job_id="job-ai-1",
        external_id="1",
        title="Applied AI Engineer",
        company="Sarvam AI",
        location="Bengaluru, India",
        description="Python, FastAPI, LLM systems.",
        skills=["Python", "FastAPI", "LLM"],
        source="ashby",
        job_url="https://jobs.ashbyhq.com/sarvam/1",
        first_seen_at=now,
        last_seen_at=now,
    )
    profile = CandidateProfile(
        headline="AI Engineer",
        total_experience_years=1.5,
        skills=["Python", "FastAPI", "Docker"],
    )

    matcher = JobMatcher(nvidia_client=StubNvidiaClient())  # type: ignore[arg-type]
    batch = await matcher.evaluate_batch(
        jobs=[job],
        profile=profile,
        preferences=SearchPreferences(),
    )
    assert len(batch.evaluated) == 1
    assert batch.evaluated[0].evaluation.match_score == 90
    assert batch.evaluated[0].evaluation.priority == "excellent"

    answers = await AnswerGenerator(StubNvidiaClient()).generate(  # type: ignore[arg-type]
        job=job, profile=profile, questions=["Why this role?"]
    )
    letter = await CoverLetterGenerator(StubNvidiaClient()).generate(  # type: ignore[arg-type]
        job=job, profile=profile
    )
    assert len(answers) == 1
    assert "Dear Hiring Team" in letter


@pytest.mark.asyncio
async def test_nvidia_client_raises_config_error_when_unconfigured() -> None:
    from ai.nvidia_client import NvidiaAIClient

    client = NvidiaAIClient(api_key=None)
    assert not client.is_configured
    with pytest.raises(NvidiaAIConfigError):
        await client.complete_json(
            system_prompt="s", user_prompt="u", response_model=AIEvaluationResult
        )


def test_eligibility_reconcile_forces_skip_when_ai_flags_experience_mismatch() -> None:
    from ai.eligibility_checker import EligibilityAssessment, EligibilityChecker

    precheck = EligibilityAssessment(eligible=True, blockers=[], uncertainties=[])
    raw_ai = AIEvaluationResult(
        eligible=True,
        match_score=73,
        priority="medium",
        experience_match=False,
        matched_skills=["Python", "LangGraph"],
        missing_skills=[],
        mandatory_requirements_met=False,
        reason="Requires 5 years experience.",
        recommendation="REVIEW",
    )
    reconciled = EligibilityChecker.reconcile_with_ai(precheck, raw_ai)
    assert reconciled.eligible is False
    assert reconciled.mandatory_requirements_met is False
    assert reconciled.recommendation == "SKIP"


def test_job_digest_preserves_full_long_description() -> None:
    from ai.job_analyzer import JobAnalyzer

    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    prefix = "Company background paragraph. " * 600  # > 18,000 chars
    tail = "\nRequired Skills: Python, LangGraph, MCP, PostgreSQL, pgvector."
    job = JobRecord(
        job_id="long-1",
        external_id="long-1",
        title="Applied AI Engineer",
        company="LongJDCo",
        location="Bengaluru, India",
        description=prefix + tail,
        source="greenhouse",
        job_url="https://boards.greenhouse.io/long/jobs/1",
        first_seen_at=now,
        last_seen_at=now,
    )
    digest = JobAnalyzer.build_job_digest(job)
    assert "LangGraph, MCP, PostgreSQL, pgvector." in digest
    capped = JobAnalyzer.build_job_digest(job, max_description_chars=100)
    assert "pgvector" not in capped


@pytest.mark.asyncio
async def test_nvidia_client_fails_over_on_degraded_model_and_handles_null_choices() -> None:
    from types import SimpleNamespace
    import httpx
    from openai import APIStatusError
    from ai.nvidia_client import NvidiaAIClient

    calls: list[str] = []

    class _FakeCompletions:
        async def create(self, *, model, **_kwargs):
            calls.append(model)
            if model == "dead/model":
                req = httpx.Request("POST", "https://integrate.api.nvidia.com/v1/chat/completions")
                resp = httpx.Response(400, request=req)
                raise APIStatusError("DEGRADED function", response=resp, body=None)
            if model == "null/model":
                return SimpleNamespace(choices=None)
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content='{"eligible": true, "match_score": 82, "priority": "high", "experience_match": true, "matched_skills": ["Python"], "missing_skills": [], "mandatory_requirements_met": true, "uncertainties": [], "reason": "ok", "recommendation": "APPLY"}'
                        )
                    )
                ]
            )

    client = NvidiaAIClient(
        api_key="test-key",
        model="dead/model",
        fallback_models=["null/model", "good/model"],
    )
    client._client = SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions()))  # type: ignore[assignment]
    res = await client.complete_json(
        system_prompt="sys",
        user_prompt="usr",
        response_model=AIEvaluationResult,
    )
    assert res.match_score == 82
    assert calls[0] == "dead/model"
    assert calls[-1] == "good/model"
    assert "dead/model" in client._cooldown_until

    # Next call skips cooled-down failed models directly
    calls.clear()
    res2 = await client.complete_json(
        system_prompt="sys",
        user_prompt="usr",
        response_model=AIEvaluationResult,
    )
    assert res2.match_score == 82
    assert calls == ["good/model"]


def test_nvidia_client_disables_thinking_only_for_nemotron_models() -> None:
    from ai.nvidia_client import NvidiaAIClient

    client = NvidiaAIClient(api_key="test-key")
    assert client._extra_body_for_model("nvidia/nemotron-3.5-super-vl-120b-a12b") == {
        "chat_template_kwargs": {"enable_thinking": False}
    }
    assert client._extra_body_for_model("nvidia/nemotron-3-ultra-550b-a55b") == {
        "chat_template_kwargs": {"enable_thinking": False}
    }
    assert client._extra_body_for_model("poolside/laguna-xs-2.1") is None

    explicit = NvidiaAIClient(api_key="test-key", reasoning_effort="low")
    assert explicit._extra_body_for_model("nvidia/nemotron-3.5-super-vl-120b-a12b") == {
        "reasoning_effort": "low"
    }


@pytest.mark.asyncio
async def test_job_matcher_unifies_roles_and_india_location_policy() -> None:
    captured_prompts: list[tuple[str, str]] = []

    class CaptureClient:
        is_configured = True

        async def complete_json(self, *, system_prompt, user_prompt, response_model, **_kwargs):
            captured_prompts.append((system_prompt, user_prompt))
            return AIEvaluationResult(
                eligible=True,
                match_score=86,
                priority="high",
                experience_match=True,
                matched_skills=["Python", "RAG", "LLM"],
                missing_skills=["Kubernetes"],
                mandatory_requirements_met=True,
                uncertainties=[],
                reason="Matches Bengaluru location and AI/ML responsibilities.",
                recommendation="APPLY",
                score_breakdown=ScoreBreakdown(
                    technical_skills=88,
                    experience=95,
                    role_relevance=90,
                    location=100,
                    education=90,
                ),
            )

    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    job = JobRecord(
        job_id="ka-ds-1",
        external_id="ka-ds-1",
        title="Data Scientist",
        company="Sankalp Capital",
        location="KA, India",
        work_mode="Onsite",
        description="Hiring an AI/ML Engineer to build RAG pipelines and LLM agents in Python.",
        skills=["Python", "RAG", "LLM"],
        source="jobspy_indeed",
        job_url="https://in.indeed.com/viewjob?jk=ka-ds-1",
        first_seen_at=now,
        last_seen_at=now,
    )
    profile = CandidateProfile(
        headline="Applied AI Engineer",
        total_experience_years=2.5,
        skills=["Python", "RAG", "LLM"],
        target_roles=["Applied AI Engineer"],
        preferred_locations=["Bengaluru"],
    )
    prefs = SearchPreferences(
        experience_max_years=2.5,
        primary_locations=["Bengaluru", "Chennai"],
        additional_locations=["KA, India", "Remote India"],
        target_roles=["Applied AI Engineer", "Data Scientist"],
    )
    matcher = JobMatcher(nvidia_client=CaptureClient())  # type: ignore[arg-type]
    ev = await matcher.evaluate_job(job=job, profile=profile, preferences=prefs, region="india")

    assert ev.evaluation.eligible is True
    assert ev.evaluation.recommendation == "APPLY"
    assert len(captured_prompts) == 1
    sys_p, usr_p = captured_prompts[0]
    assert "KA, India" in sys_p
    assert "accepted_work_modes" in usr_p
    assert "Data Scientist" in usr_p
    assert "Bengaluru / Bangalore (KA, India, Karnataka)" in usr_p
    assert "experience_rule" in usr_p


