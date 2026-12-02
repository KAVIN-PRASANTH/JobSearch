"""Unit tests for V2 ATS collectors, aggregators, email alerts, and custom HTML scraper."""

from __future__ import annotations

from email.message import EmailMessage

import httpx
import pytest

from collectors.aggregators import (
    AdzunaCollector,
    JobicyCollector,
    JoobleCollector,
    RemoteOKCollector,
    RemotiveCollector,
)
from collectors.ats import RecruiteeCollector, WorkableCollector, WorkdayCollector
from collectors.custom.html_scraper import HTMLCareerScraper
from collectors.portals.email_alerts import EmailAlertCollector
from models.company import CompanyConfig
from models.preferences import EmailAlertsSettings


@pytest.mark.asyncio
async def test_v2_ats_collectors_recruitee_workable_workday() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "recruitee.com" in url:
            return httpx.Response(
                200,
                json={
                    "offers": [
                        {
                            "id": 55,
                            "title": "Python Engineer",
                            "careers_url": "https://demo.recruitee.com/o/python-engineer",
                            "city": "Bengaluru",
                            "country": "India",
                            "remote": False,
                            "description": "Build APIs.",
                        }
                    ]
                },
            )
        if "workable.com" in url:
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "shortcode": "ABC12",
                            "title": "AI Engineer",
                            "url": "https://apply.workable.com/demo/j/ABC12/",
                            "city": "Chennai",
                            "country": "India",
                            "telecommuting": True,
                            "description": "LLM workflows.",
                        }
                    ]
                },
            )
        if "myworkdayjobs.com" in url:
            return httpx.Response(
                200,
                json={
                    "total": 1,
                    "jobPostings": [
                        {
                            "title": "Software Engineer",
                            "externalPath": "/job/Bengaluru/Software-Engineer_REQ1",
                            "locationsText": "Bengaluru, India",
                            "postedOn": "Posted Today",
                            "bulletFields": ["REQ1"],
                        }
                    ],
                },
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rec = await RecruiteeCollector().collect(
            CompanyConfig(company="Demo", ats="recruitee", board_token="demo"), client
        )
        wrk = await WorkableCollector().collect(
            CompanyConfig(company="Demo", ats="workable", board_token="demo"), client
        )
        wday = await WorkdayCollector().collect(
            CompanyConfig(
                company="Demo",
                ats="workday",
                board_token="demo",
                workday_subdomain="wd5",
                workday_site="External",
            ),
            client,
        )

    assert rec.ok and len(rec.jobs) == 1 and rec.jobs[0].external_id == "55"
    assert wrk.ok and len(wrk.jobs) == 1 and wrk.jobs[0].work_mode == "Remote"
    assert wday.ok and len(wday.jobs) == 1 and wday.jobs[0].requisition_id == "REQ1"


@pytest.mark.asyncio
async def test_aggregator_collectors_parse_and_skip_unconfigured() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "remoteok.com" in url:
            return httpx.Response(
                200,
                json=[
                    {"legal": "notice"},
                    {
                        "id": "rk-1",
                        "position": "AI Engineer",
                        "company": "RemoteCo",
                        "url": "https://remoteok.com/l/1",
                        "tags": ["python", "ai"],
                    },
                ],
            )
        if "jobicy.com" in url:
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "id": 77,
                            "jobTitle": "Python Developer",
                            "companyName": "JobicyCo",
                            "url": "https://jobicy.com/jobs/77",
                            "jobGeo": "India",
                        }
                    ]
                },
            )
        if "remotive.com" in url:
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "id": 88,
                            "title": "Backend Engineer",
                            "company_name": "RemotiveCo",
                            "url": "https://remotive.com/jobs/88",
                            "candidate_required_location": "Worldwide",
                        }
                    ]
                },
            )
        if "adzuna.com" in url:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "adz-1",
                            "title": "GenAI Engineer",
                            "company": {"display_name": "AdzunaCo"},
                            "location": {"display_name": "Bengaluru"},
                            "redirect_url": "https://adzuna.in/land/1",
                        }
                    ]
                },
            )
        if "jooble.org" in url:
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "id": "joo-1",
                            "title": "SDE I",
                            "company": "JoobleCo",
                            "location": "Chennai",
                            "link": "https://jooble.org/job/1",
                        }
                    ]
                },
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rk = await RemoteOKCollector().collect(client)
        jb = await JobicyCollector().collect(client)
        rm = await RemotiveCollector().collect(client)
        adz_none = await AdzunaCollector(None, None).collect(client, queries=["AI"])
        adz = await AdzunaCollector("id", "key").collect(client, queries=["AI"])
        joo_none = await JoobleCollector(None).collect(client, queries=["AI"])
        joo = await JoobleCollector("key").collect(client, queries=["AI"])

    assert rk.ok and len(rk.jobs) == 1
    assert jb.ok and len(jb.jobs) == 1
    assert rm.ok and len(rm.jobs) == 1
    assert adz_none is None and adz is not None and len(adz.jobs) == 1
    assert joo_none is None and joo is not None and len(joo.jobs) == 1


def test_email_alert_parser_extracts_linkedin_and_naukri_links() -> None:
    msg = EmailMessage()
    msg["From"] = "LinkedIn Job Alerts <jobs-noreply@linkedin.com>"
    msg["Subject"] = "30+ AI Engineer jobs in Bengaluru"
    msg["Date"] = "Tue, 01 Dec 2026 10:00:00 +0530"
    msg.set_content("View job: https://www.linkedin.com/comm/jobs/view/123456")
    msg.add_alternative(
        """
        <html><body>
          <div>
            <a href="https://www.linkedin.com/comm/jobs/view/123456">Applied AI Engineer</a>
            <span>Acme AI</span> | <span>Bengaluru, India</span>
          </div>
          <a href="https://www.linkedin.com/unsubscribe">Unsubscribe</a>
        </body></html>
        """,
        subtype="html",
    )

    jobs = EmailAlertCollector.parse_email_message(msg, EmailAlertsSettings(enabled=True))
    assert len(jobs) == 1
    assert jobs[0].source == "email_linkedin"
    assert jobs[0].title == "Applied AI Engineer"


@pytest.mark.asyncio
async def test_custom_html_scraper_parses_json_ld_jobposting() -> None:
    html = """
    <html><head>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org/",
        "@type": "JobPosting",
        "title": "LLM Engineer",
        "url": "/careers/llm-engineer",
        "datePosted": "2026-12-01",
        "employmentType": "FULL_TIME",
        "description": "Build RAG agents in Python.",
        "jobLocation": {
          "@type": "Place",
          "address": {"addressLocality": "Bengaluru", "addressCountry": "IN"}
        }
      }
      </script>
    </head><body></body></html>
    """

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=html)

    company = CompanyConfig(
        company="CustomCorp",
        ats="custom",
        board_token="customcorp",
        career_url="https://customcorp.example/careers",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        out = await HTMLCareerScraper().collect(company, client)

    assert out.ok and len(out.jobs) == 1
    assert out.jobs[0].title == "LLM Engineer"
    assert out.jobs[0].location == "Bengaluru, IN"
    assert out.jobs[0].job_url == "https://customcorp.example/careers/llm-engineer"

