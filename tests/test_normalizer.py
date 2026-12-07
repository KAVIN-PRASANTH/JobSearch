"""Unit tests for JobNormalizer."""

from __future__ import annotations

from datetime import datetime, timezone

from models.job import RawJob
from processing.normalizer import JobNormalizer


def test_normalizer_unescapes_html_and_preserves_missing_fields() -> None:
    normalizer = JobNormalizer("Asia/Kolkata")
    raw = RawJob(
        external_id="gh-101",
        title="Applied AI Engineer",
        company="Example AI",
        location="Bengaluru, India",
        work_mode="hybrid",
        employment_type="FullTime",
        description=(
            "&lt;div&gt;&lt;p&gt;We are looking for 1-3 years of experience "
            "building LLM and RAG pipelines in Python, FastAPI, and Docker.&lt;/p&gt;"
            "&lt;p&gt;Over 10 years of company growth!&lt;/p&gt;&lt;/div&gt;"
        ),
        source="greenhouse",
        job_url="https://boards.greenhouse.io/example/jobs/101",
        posted_at=None,
        salary=None,
    )
    seen = datetime(2026, 12, 1, 10, 30, tzinfo=timezone.utc)
    job = normalizer.normalize(raw, seen_at=seen)

    assert "<p>" not in job.description
    assert "1-3 years of experience" in job.description
    assert job.experience_min == 1
    assert job.experience_max == 3
    assert job.work_mode == "Hybrid"
    assert job.employment_type == "Full-time"
    assert job.posted_at is None
    assert job.salary is None
    assert job.first_seen_at.utcoffset().total_seconds() == 5.5 * 3600
    assert {"Python", "FastAPI", "Docker", "RAG", "LLM"}.issubset(set(job.skills))


def test_normalizer_does_not_hallucinate_experience_from_unrelated_numbers() -> None:
    normalizer = JobNormalizer("Asia/Kolkata")
    raw = RawJob(
        external_id="lev-1",
        title="Software Engineer",
        company="Acme",
        location="Chennai, India",
        description="Founded 12 years ago, we serve 5 million users globally.",
        source="lever",
        job_url="https://jobs.lever.co/acme/1",
    )
    job = normalizer.normalize(raw)

    assert job.experience_min is None
    assert job.experience_max is None


def test_normalizer_extracts_experience_from_title_when_absent_in_body() -> None:
    normalizer = JobNormalizer("Asia/Kolkata")
    raw = RawJob(
        external_id="lev-2",
        title="Software Engineer - Full Stack (6+ years)",
        company="Coupa",
        location="Bangalore, India",
        description="Build scalable web apps.",
        source="lever",
        job_url="https://jobs.lever.co/coupa/2",
    )
    job = normalizer.normalize(raw)

    assert job.experience_min == 6
    assert job.experience_max is None


def test_normalizer_extracts_decimal_experience_ranges() -> None:
    normalizer = JobNormalizer("Asia/Kolkata")
    raw = RawJob(
        external_id="lev-3",
        title="Applied AI Engineer",
        company="Demo",
        location="Coimbatore, India",
        description="Looking for 1.5-2.5 years of experience in Python and RAG.",
        source="lever",
        job_url="https://jobs.lever.co/demo/3",
    )
    job = normalizer.normalize(raw)

    assert job.experience_min == 1.5
    assert job.experience_max == 2.5


def test_normalizer_extracts_naukri_url_and_prose_experience_without_false_positives() -> None:
    normalizer = JobNormalizer("Asia/Kolkata")

    naukri_url_job = normalizer.normalize(
        RawJob(
            external_id="nk-1",
            title="Walk-in || Gen AI Engineer",
            company="Wipro",
            location="Bengaluru",
            description="Strong hands-on experience in Python and Gen AI.",
            source="jobspy_naukri",
            job_url="https://www.naukri.com/job-listings-gen-ai-engineer-wipro-bengaluru-6-to-11-years-071226001708",
        )
    )
    assert naukri_url_job.experience_min == 6
    assert naukri_url_job.experience_max == 11

    prose_job = normalizer.normalize(
        RawJob(
            external_id="nk-2",
            title="Agentic AI Engineer",
            company="TechCo",
            description="Has 5 years experience in Python, Data science.",
            source="jobspy_naukri",
            job_url="https://www.naukri.com/job-listings-agentic-ai-engineer-techco",
        )
    )
    assert prose_job.experience_min == 5

    blurb_job = normalizer.normalize(
        RawJob(
            external_id="gh-2",
            title="AI Engineer",
            company="Startup",
            description="A fintech startup with 10 years of innovation serving clients.",
            source="greenhouse",
            job_url="https://boards.greenhouse.io/startup/1",
        )
    )
    assert blurb_job.experience_min is None

