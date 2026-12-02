"""Unit tests for Deduplicator."""

from __future__ import annotations

from datetime import datetime, timezone

from models.job import JobRecord
from processing.deduplicator import Deduplicator, canonicalize_url


def _make_job(
    *,
    job_id: str,
    external_id: str,
    source: str,
    company: str = "Razorpay",
    title: str = "AI Engineer",
    location: str = "Bengaluru, India",
    job_url: str = "https://boards.greenhouse.io/razorpay/jobs/1",
    apply_url: str | None = None,
    requisition_id: str | None = None,
    description: str = "Build production Python LLM and RAG services for fintech workflows across our platform with FastAPI and Docker.",
) -> JobRecord:
    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    return JobRecord(
        job_id=job_id,
        external_id=external_id,
        title=title,
        company=company,
        location=location,
        description=description,
        source=source,
        job_url=job_url,
        apply_url=apply_url or job_url,
        first_seen_at=now,
        last_seen_at=now,
        requisition_id=requisition_id,
    )


def test_canonicalize_url_strips_tracking_params() -> None:
    url = "https://Boards.Greenhouse.io/razorpay/jobs/1/?gh_src=abcd&utm_source=linkedin"
    assert canonicalize_url(url) == "https://boards.greenhouse.io/razorpay/jobs/1"


def test_deduplicator_merges_cross_source_and_prefers_official_ats() -> None:
    dedup = Deduplicator()
    portal_job = _make_job(
        job_id="id-indeed",
        external_id="ind-99",
        source="jobspy_indeed",
        location="Bangalore, Karnataka",
        job_url="https://in.indeed.com/viewjob?jk=ind99",
        description="Short snippet from portal.",
    )
    ats_job = _make_job(
        job_id="id-gh",
        external_id="gh-55",
        source="greenhouse",
        location="Bengaluru, India",
        job_url="https://boards.greenhouse.io/razorpay/jobs/55",
    )

    res1 = dedup.process_batch([portal_job])
    assert len(res1.new_jobs) == 1

    res2 = dedup.process_batch([ats_job])
    assert len(res2.new_jobs) == 0
    assert res2.duplicates_skipped == 1
    assert res2.official_upgrades == 1
    assert dedup.records["id-indeed"]["job_url"] == "https://boards.greenhouse.io/razorpay/jobs/55"
    assert dedup.records["id-indeed"]["is_official"] is True


def test_deduplicator_keeps_distinct_same_ats_requisitions_separate() -> None:
    dedup = Deduplicator()
    req_a = _make_job(
        job_id="id-a",
        external_id="1001",
        source="greenhouse",
        title="Software Engineer",
        location="Bengaluru, India",
        job_url="https://boards.greenhouse.io/razorpay/jobs/1001",
        requisition_id="REQ-A",
        description="Team A payments infrastructure backend engineering role in Python and Go with distributed systems focus and microservices.",
    )
    req_b = _make_job(
        job_id="id-b",
        external_id="1002",
        source="greenhouse",
        title="Software Engineer",
        location="Bengaluru, India",
        job_url="https://boards.greenhouse.io/razorpay/jobs/1002",
        requisition_id="REQ-B",
        description="Team B banking risk ML platform role building evaluation pipelines, inference services, and data tooling in Python.",
    )

    res = dedup.process_batch([req_a, req_b])
    assert len(res.new_jobs) == 2
    assert res.duplicates_skipped == 0


def test_deduplicator_rebuilds_from_persisted_jobs() -> None:
    job = _make_job(job_id="id-1", external_id="101", source="ashby")
    dedup = Deduplicator()
    rebuilt = dedup.rebuild_from_jobs([job])
    assert rebuilt == 1

    res = dedup.process_batch([job])
    assert len(res.new_jobs) == 0
    assert res.duplicates_skipped == 1


def test_deduplicator_preserves_multi_city_postings_sharing_req_id() -> None:
    dedup = Deduplicator()
    us_job = _make_job(
        job_id="id-us",
        external_id="8001",
        source="greenhouse",
        company="Databricks",
        title="Software Engineer",
        location="San Francisco, CA",
        job_url="https://boards.greenhouse.io/databricks/jobs/8001",
        requisition_id="P-375",
    )
    india_job = _make_job(
        job_id="id-in",
        external_id="8002",
        source="greenhouse",
        company="Databricks",
        title="Software Engineer",
        location="Bengaluru, India",
        job_url="https://boards.greenhouse.io/databricks/jobs/8002",
        requisition_id="P-375",
    )

    res = dedup.process_batch([us_job, india_job])
    assert len(res.new_jobs) == 2
    assert res.duplicates_skipped == 0

