"""Unit tests for ATS and JobSpy collectors using mocked transports."""

from __future__ import annotations

import httpx
import pandas as pd
import pytest

from collectors.ats import (
    AshbyCollector,
    GreenhouseCollector,
    LeverCollector,
    SmartRecruitersCollector,
)
from collectors.portals import JobSpyCollector
from models.company import CompanyConfig
from models.preferences import JobSpySourceSettings


@pytest.mark.asyncio
async def test_greenhouse_collector_parses_jobs_and_metadata() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "boards-api.greenhouse.io/v1/boards/demo/jobs" in str(request.url)
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": 9901,
                        "title": "Applied AI Engineer",
                        "absolute_url": "https://boards.greenhouse.io/demo/jobs/9901",
                        "location": {"name": "Bengaluru, India"},
                        "first_published": "2026-12-01T10:00:00Z",
                        "requisition_id": "REQ-42",
                        "departments": [{"name": "AI Platform"}],
                        "metadata": [
                            {"name": "Employment Type", "value": "Full-time"},
                            {"name": "Workplace Type", "value": "Hybrid"},
                        ],
                        "content": "&lt;p&gt;Build LLM agents in Python.&lt;/p&gt;",
                    }
                ]
            },
        )

    company = CompanyConfig(company="Demo AI", ats="greenhouse", board_token="demo")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        outcome = await GreenhouseCollector().collect(company, client)

    assert outcome.ok
    assert len(outcome.jobs) == 1
    job = outcome.jobs[0]
    assert job.external_id == "9901"
    assert job.requisition_id == "REQ-42"
    assert job.work_mode == "Hybrid"
    assert job.employment_type == "Full-time"
    assert job.is_official_source is True


@pytest.mark.asyncio
async def test_lever_collector_parses_lists_and_epoch_ms() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {
                    "id": "uuid-123",
                    "text": "Python Developer",
                    "hostedUrl": "https://jobs.lever.co/demo/uuid-123",
                    "applyUrl": "https://jobs.lever.co/demo/uuid-123/apply",
                    "createdAt": 1796112000000,
                    "workplaceType": "remote",
                    "categories": {
                        "location": "Chennai, India",
                        "commitment": "Full-time",
                        "team": "Backend",
                    },
                    "descriptionPlain": "Join our backend team.",
                    "lists": [
                        {"text": "Requirements", "content": "<li>1-3 years in Python</li>"}
                    ],
                }
            ],
        )

    company = CompanyConfig(company="Demo Lever", ats="lever", board_token="demo")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        outcome = await LeverCollector().collect(company, client)

    assert outcome.ok
    assert len(outcome.jobs) == 1
    job = outcome.jobs[0]
    assert job.external_id == "uuid-123"
    assert job.location == "Chennai, India"
    assert "1-3 years in Python" in (job.description or "")
    assert job.apply_url == "https://jobs.lever.co/demo/uuid-123/apply"


@pytest.mark.asyncio
async def test_ashby_collector_combines_secondary_locations_and_filters_unlisted() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": "ash-1",
                        "title": "GenAI Engineer",
                        "jobUrl": "https://jobs.ashbyhq.com/demo/ash-1",
                        "applyUrl": "https://jobs.ashbyhq.com/demo/ash-1/application",
                        "location": "San Francisco",
                        "secondaryLocations": [{"location": "Bengaluru, India"}],
                        "workplaceType": "Hybrid",
                        "employmentType": "FullTime",
                        "isListed": True,
                        "publishedAt": "2026-12-01T08:00:00Z",
                        "descriptionPlain": "Work on RAG pipelines with Python.",
                    },
                    {
                        "id": "ash-hidden",
                        "title": "Hidden Role",
                        "jobUrl": "https://jobs.ashbyhq.com/demo/ash-hidden",
                        "isListed": False,
                    },
                ]
            },
        )

    company = CompanyConfig(company="Demo Ashby", ats="ashby", board_token="demo")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        outcome = await AshbyCollector().collect(company, client)

    assert outcome.ok
    assert len(outcome.jobs) == 1
    assert outcome.jobs[0].location == "San Francisco | Bengaluru, India"


@pytest.mark.asyncio
async def test_smartrecruiters_collector_paginates_and_handles_http_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params.get("offset", "0"))
        if offset == 0:
            return httpx.Response(
                200,
                json={
                    "totalFound": 2,
                    "offset": 0,
                    "limit": 1,
                    "content": [
                        {
                            "id": "sr-1",
                            "name": "Software Engineer",
                            "location": {"city": "Bengaluru", "country": "in", "hybrid": True},
                            "typeOfEmployment": {"label": "Full-time"},
                            "releasedDate": "2026-11-30T10:00:00Z",
                        }
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "totalFound": 2,
                "offset": 1,
                "limit": 1,
                "content": [
                    {
                        "id": "sr-2",
                        "name": "AI Engineer",
                        "location": {"fullLocation": "Chennai, India"},
                        "typeOfEmployment": {"label": "Full-time"},
                        "releasedDate": "2026-12-01T10:00:00Z",
                    }
                ],
            },
        )

    company = CompanyConfig(
        company="Demo SR", ats="smartrecruiters", board_token="DemoSR"
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        outcome = await SmartRecruitersCollector().collect(company, client)

    assert outcome.ok
    assert [j.external_id for j in outcome.jobs] == ["sr-1", "sr-2"]
    assert outcome.jobs[0].work_mode == "Hybrid"

    def error_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"message": "Not Found"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(error_handler)) as client:
        err_outcome = await SmartRecruitersCollector().collect(company, client)

    assert not err_outcome.ok
    assert err_outcome.error is not None


@pytest.mark.asyncio
async def test_jobspy_collector_handles_nan_and_site_isolation() -> None:
    def fake_scrape(**kwargs):
        if kwargs["site_name"] == ["google"]:
            raise RuntimeError("Simulated Google Jobs block")
        return pd.DataFrame(
            [
                {
                    "id": "ind-1",
                    "site": "indeed",
                    "title": "Python Developer",
                    "company": "Acme India",
                    "location": "Bengaluru, Karnataka",
                    "job_url": "https://in.indeed.com/viewjob?jk=ind1",
                    "job_url_direct": float("nan"),
                    "description": "Build FastAPI services with 1-3 years experience.",
                    "date_posted": float("nan"),
                    "job_type": "fulltime",
                    "is_remote": False,
                    "min_amount": float("nan"),
                    "max_amount": float("nan"),
                    "currency": float("nan"),
                    "interval": float("nan"),
                }
            ]
        )

    settings = JobSpySourceSettings(
        enabled=True,
        sites=["indeed", "google"],
        search_queries=["Python Developer"],
        locations=["Bengaluru, Karnataka, India"],
    )
    outcomes = await JobSpyCollector(scrape_fn=fake_scrape).collect(settings)

    assert len(outcomes) == 2
    indeed_out, google_out = outcomes
    assert indeed_out.ok
    assert len(indeed_out.jobs) == 1
    assert indeed_out.jobs[0].posted_at is None
    assert indeed_out.jobs[0].salary is None
    assert not google_out.ok
    assert "Simulated Google Jobs block" in (google_out.error or "")


@pytest.mark.asyncio
async def test_jobspy_collector_parses_experience_range_and_url_slug() -> None:
    def fake_scrape(**kwargs):
        return pd.DataFrame(
            [
                {
                    "id": "nk-wipro-1",
                    "site": "naukri",
                    "title": "Walk-in || Gen AI Engineer",
                    "company": "Wipro",
                    "location": "Bengaluru",
                    "job_url": "https://www.naukri.com/job-listings-gen-ai-engineer-wipro-bengaluru-6-to-11-years-071226001708",
                    "description": "Python and GenAI development.",
                    "experience_range": "6-11 Yrs",
                }
            ]
        )

    settings = JobSpySourceSettings(
        enabled=True,
        sites=["naukri"],
        search_queries=["Gen AI Engineer"],
        locations=["Bengaluru, Karnataka, India"],
    )
    outcomes = await JobSpyCollector(scrape_fn=fake_scrape).collect(settings)
    assert len(outcomes) == 1 and outcomes[0].ok
    assert outcomes[0].jobs[0].experience_min == 6
    assert outcomes[0].jobs[0].experience_max == 11

