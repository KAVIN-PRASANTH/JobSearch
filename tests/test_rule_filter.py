"""Unit tests for RuleFilter and freshness checks."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from models.job import JobRecord
from models.preferences import SearchPreferences
from processing.rule_filter import RuleFilter


def _prefs() -> SearchPreferences:
    return SearchPreferences(
        experience_min_years=0,
        experience_max_years=3,
        primary_locations=["Bengaluru", "Bangalore", "Chennai", "Coimbatore"],
        additional_locations=["Remote India", "India"],
        employment_types=["Full-time"],
        target_roles=["AI Engineer", "Python Developer", "Software Engineer"],
        excluded_title_keywords=["Intern", "Senior", "Principal", "Manager"],
        enforce_freshness=False,
    )


def _job(**overrides) -> JobRecord:
    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    defaults = dict(
        job_id="job-1",
        external_id="1",
        title="Applied AI Engineer",
        company="Sarvam AI",
        location="Bengaluru, India",
        work_mode="Hybrid",
        employment_type="Full-time",
        description="Build LLM pipelines in Python.",
        skills=["Python", "LLM"],
        source="ashby",
        job_url="https://jobs.ashbyhq.com/sarvam/1",
        first_seen_at=now,
        last_seen_at=now,
        posted_at=now - timedelta(hours=6),
    )
    defaults.update(overrides)
    return JobRecord(**defaults)


def _strict_prefs() -> SearchPreferences:
    return SearchPreferences(
        experience_min_years=0,
        experience_max_years=2.5,
        primary_locations=["Bengaluru", "Bangalore", "Chennai", "Coimbatore"],
        additional_locations=["Remote India", "Remote - India", "KA, India", "TN, India"],
        employment_types=["Full-time"],
        target_roles=["AI Engineer", "Python Developer", "Software Engineer"],
        excluded_title_keywords=["Intern", "Senior", "Sr.", "Sr", "Principal", "Manager"],
        freshness_hours=24,
        freshness_hours_career_pages=72,
        enforce_freshness=True,
        require_posted_at_for_portals=True,
        require_posted_at_for_career_pages=True,
    )


def test_rule_filter_keeps_unspecified_experience_and_valid_location() -> None:
    rf = RuleFilter(_prefs())
    decision = rf.evaluate(
        _job(experience_min=None, experience_max=None),
        reference_time=datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc),
    )
    assert decision.passed
    assert any("unspecified" in r.lower() for r in decision.reasons)


def test_rule_filter_rejects_high_experience_and_senior_titles() -> None:
    rf = RuleFilter(_prefs())

    high_exp = rf.evaluate(_job(experience_min=5, experience_max=8))
    assert not high_exp.passed
    assert high_exp.rejected_by == "experience"

    senior_title = rf.evaluate(_job(title="Senior AI Engineer"))
    assert not senior_title.passed
    assert senior_title.rejected_by == "excluded_title"


def test_rule_filter_rejects_foreign_locations_and_non_target_roles() -> None:
    rf = RuleFilter(_prefs())

    us_job = rf.evaluate(_job(location="San Francisco, CA", work_mode="Remote"))
    assert not us_job.passed
    assert us_job.rejected_by == "location"

    sales_job = rf.evaluate(_job(title="Enterprise Account Executive"))
    assert not sales_job.passed
    assert sales_job.rejected_by == "role_relevance"


def test_rule_filter_warns_when_upper_experience_exceeds_max() -> None:
    rf = RuleFilter(_prefs())
    decision = rf.evaluate(_job(experience_min=2, experience_max=5))
    assert decision.passed
    assert any("exceeds" in w.lower() for w in decision.warnings)


def test_rule_filter_rejects_sr_abbreviations_and_non_target_indian_cities() -> None:
    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    rf = RuleFilter(_strict_prefs())

    sr_dot = rf.evaluate(_job(title="Sr. Software Engineer"), reference_time=now)
    assert not sr_dot.passed
    assert sr_dot.rejected_by == "excluded_title"

    sr_plain = rf.evaluate(_job(title="Sr Production Engineer"), reference_time=now)
    assert not sr_plain.passed
    assert sr_plain.rejected_by == "excluded_title"

    pune = rf.evaluate(_job(location="Pune, MH, India"), reference_time=now)
    assert not pune.passed
    assert pune.rejected_by == "location"

    india_only = rf.evaluate(_job(location="India"), reference_time=now)
    assert india_only.passed


def test_rule_filter_skill_first_allows_unusual_titles_and_blocks_non_tech() -> None:
    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    rf = RuleFilter(
        _strict_prefs(),
        candidate_skills={"python", "fastapi", "langgraph", "pgvector", "mcp", "postgresql"},
    )

    fde = rf.evaluate(_job(title="Forward Deployed Engineer"), reference_time=now)
    assert fde.passed

    art_ai = rf.evaluate(_job(title="Artificial Intelligence Engineer"), reference_time=now)
    assert art_ai.passed

    mts = rf.evaluate(
        _job(
            title="Member of Technical Staff",
            description="Build Python FastAPI and LangGraph services with PostgreSQL pgvector.",
        ),
        reference_time=now,
    )
    assert mts.passed

    weird_skill = rf.evaluate(
        _job(
            title="Founding Builder",
            description="Own our FastAPI backend, LangGraph agent loop, and pgvector database.",
        ),
        reference_time=now,
    )
    assert weird_skill.passed

    accountant = rf.evaluate(
        _job(
            title="Accountant",
            description="Work at an AI startup building LLM tools; familiarity with Python/SQL nice to have.",
        ),
        reference_time=now,
    )
    assert not accountant.passed
    assert accountant.rejected_by == "role_relevance"

    recruiter = rf.evaluate(
        _job(
            title="Technical Recruiter",
            description="Hire Python, FastAPI, and LLM engineers.",
        ),
        reference_time=now,
    )
    assert not recruiter.passed
    assert recruiter.rejected_by == "role_relevance"

    qa_auto = rf.evaluate(
        _job(
            title="QA Automation Engineer GenAI & LLM Testing",
            description="Python and pytest automation.",
        ),
        reference_time=now,
    )
    assert not qa_auto.passed
    assert qa_auto.rejected_by == "role_relevance"

    wipro_url_exp = rf.evaluate(
        _job(
            title="Walk-in || Gen AI Engineer",
            company="Wipro",
            source="jobspy_naukri",
            description="Hands-on Python and Generative AI.",
            experience_min=None,
            experience_max=None,
            job_url="https://www.naukri.com/job-listings-gen-ai-engineer-wipro-bengaluru-6-to-11-years-071226001708",
        ),
        reference_time=now,
    )
    assert not wipro_url_exp.passed
    assert wipro_url_exp.rejected_by == "experience"

    long_tail_skill_job = _job(
        title="Founding Builder",
        description=("About our mission and values. " * 400)
        + "\nTech stack: FastAPI, LangGraph, pgvector, PostgreSQL.",
    )
    assert rf.evaluate(long_tail_skill_job, reference_time=now).passed


def test_rule_filter_enforces_24h_portals_72h_career_pages_and_2_5y_limit() -> None:
    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    rf = RuleFilter(_strict_prefs())

    # Portal at 30h -> rejected (>24h)
    portal_30h = rf.evaluate(
        _job(source="jobspy_linkedin", posted_at=now - timedelta(hours=30)),
        reference_time=now,
    )
    assert not portal_30h.passed and portal_30h.rejected_by == "freshness"

    # Portal at 20h -> accepted (<=24h)
    portal_20h = rf.evaluate(
        _job(source="jobspy_glassdoor", posted_at=now - timedelta(hours=20)),
        reference_time=now,
    )
    assert portal_20h.passed

    # Career page at 60h -> accepted (<=72h / 3 days)
    ats_60h = rf.evaluate(
        _job(source="greenhouse", posted_at=now - timedelta(hours=60)),
        reference_time=now,
    )
    assert ats_60h.passed

    # Career page at 80h -> rejected (>72h)
    ats_80h = rf.evaluate(
        _job(source="greenhouse", posted_at=now - timedelta(hours=80)),
        reference_time=now,
    )
    assert not ats_80h.passed and ats_80h.rejected_by == "freshness"

    # Missing posted_at -> rejected when strict
    missing_ts = rf.evaluate(
        _job(source="ashby", posted_at=None),
        reference_time=now,
    )
    assert not missing_ts.passed and missing_ts.rejected_by == "freshness"

    # Experience bounds vs 2.5 years
    exp_3_plus = rf.evaluate(
        _job(source="ashby", posted_at=now - timedelta(hours=10), experience_min=3, experience_max=5),
        reference_time=now,
    )
    assert not exp_3_plus.passed and exp_3_plus.rejected_by == "experience"

    exp_2_4 = rf.evaluate(
        _job(source="ashby", posted_at=now - timedelta(hours=10), experience_min=2, experience_max=4),
        reference_time=now,
    )
    assert exp_2_4.passed

