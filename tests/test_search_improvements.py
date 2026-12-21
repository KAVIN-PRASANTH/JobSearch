"""Unit tests for expanded coverage, collectors, baseline tracking, adaptive scheduling, and metrics."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from api import create_app
from collectors.aggregators import (
    CodingChallengesCollector,
    HasJobCollector,
    HimalayasCollector,
    UnstopCollector,
    WeWorkRemotelyCollector,
)
from collectors.ats import GreenhouseCollector, PortalATSCollector, RipplingCollector, SmartRecruitersCollector
from collectors.portals.jobspy import JobSpyCollector
from collectors.portals.telegram_channels import TelegramChannelsCollector
from config.settings import Settings
from core.engine import JobHunterEngine
from core.scheduler import JobHunterScheduler
from models.candidate import CandidateProfile
from models.company import CompanyConfig
from models.evaluation import AIEvaluationResult, EvaluatedJobRecord
from models.job import JobRecord, RawJob, RelevantJobRecord
from models.preferences import JobSpySourceSettings, SearchPreferences
from processing.ai_requirements_tracker import AIRequirementsTracker
from processing.deduplicator import Deduplicator
from processing.normalizer import JobNormalizer
from processing.rule_filter import RuleFilter, extract_candidate_skill_tokens
from storage.file_manager import FileManager
from storage.metrics_manager import SearchMetricsManager


@pytest.mark.asyncio
async def test_jobspy_search_plan_boolean_per_site_and_remote_india() -> None:
    calls: list[dict] = []

    def fake_scrape_jobs(**kwargs):
        calls.append(kwargs)
        return pd.DataFrame()

    collector = JobSpyCollector(scrape_fn=fake_scrape_jobs)
    settings = JobSpySourceSettings(
        sites=["indeed", "glassdoor", "naukri"],
        search_queries=["Applied AI Engineer", "LLM Engineer"],
        secondary_search_queries=["Software Developer"],
        boolean_query_groups=['("Applied AI Engineer" OR "LLM Engineer")'],
        secondary_boolean_query_groups=['("Software Developer" OR "SDE I")'],
        boolean_supported_sites=["indeed", "glassdoor"],
        locations=["Bengaluru, Karnataka", "India"],
        include_remote_india_search=True,
        results_wanted=30,
        results_wanted_per_site={"indeed": 30, "glassdoor": 25, "naukri": 20},
        hours_old=24,
        recovery_hours_old=36,
    )

    indeed_plan = collector._build_search_plan("indeed", settings, None)
    naukri_plan = collector._build_search_plan("naukri", settings, None)

    assert len(indeed_plan) == 6  # 2 boolean groups * (2 locations + Remote India)
    assert any(is_rem and loc == "India" for _, loc, is_rem in indeed_plan)
    assert len(naukri_plan) == 8  # 3 plain queries * 2 locations + top 2 Remote India

    await collector.collect(settings, recovery_sites={"indeed"})
    indeed_calls = [c for c in calls if "indeed" in c["site_name"]]
    naukri_calls = [c for c in calls if "naukri" in c["site_name"]]
    glassdoor_calls = [c for c in calls if "glassdoor" in c["site_name"]]
    assert all(c["hours_old"] == 36 and c["results_wanted"] == 30 for c in indeed_calls)
    assert all(c["hours_old"] == 24 and c["results_wanted"] == 20 for c in naukri_calls)
    assert all(c["hours_old"] == 24 and c["results_wanted"] == 25 for c in glassdoor_calls)


@pytest.mark.asyncio
async def test_jobspy_collector_dedups_known_ids_and_tracks_telemetry() -> None:
    calls: list[dict] = []

    def fake_scrape_jobs(**kwargs):
        calls.append(kwargs)
        return pd.DataFrame(
            [
                {
                    "id": "ext-known",
                    "title": "AI Engineer",
                    "company": "OldCorp",
                    "location": "Bengaluru",
                    "job_url": "https://indeed.com/viewjob?jk=known",
                    "description": "Python FastAPI",
                    "date_posted": "2026-12-01",
                },
                {
                    "id": "ext-new",
                    "title": "LLM Engineer",
                    "company": "NewCorp",
                    "location": "Chennai",
                    "job_url": "https://indeed.com/viewjob?jk=new1",
                    "description": "LangGraph Agents",
                    "date_posted": "2026-12-01",
                },
            ]
        )

    collector = JobSpyCollector(scrape_fn=fake_scrape_jobs)
    settings = JobSpySourceSettings(
        sites=["indeed"],
        boolean_query_groups=['("LLM Engineer")'],
        boolean_supported_sites=["indeed"],
        locations=["Bengaluru, Karnataka"],
        include_remote_india_search=False,
    )
    outcomes = await collector.collect(
        settings, known_external_ids={"jobspy_indeed:ext-known"}
    )
    assert len(outcomes) == 1
    assert outcomes[0].ok
    assert [j.external_id for j in outcomes[0].jobs] == ["ext-new"]
    assert outcomes[0].jobs[0].search_query is not None
    assert len(outcomes[0].query_stats) == 1

    # Verify df.attrs['errors'] rate-limit circuit breaker stops after 2 hits
    rl_calls = 0

    def blocked_scrape_jobs(**kwargs):
        nonlocal rl_calls
        rl_calls += 1
        df = pd.DataFrame()
        df.attrs = {"errors": {"naukri": "response status code 406 (recaptcha required)"}}
        return df

    blocked_collector = JobSpyCollector(scrape_fn=blocked_scrape_jobs)
    blocked_settings = JobSpySourceSettings(
        sites=["naukri"],
        search_queries=["AI Engineer", "Python Engineer", "ML Engineer", "Backend Engineer"],
        locations=["Bengaluru, Karnataka", "Chennai, Tamil Nadu"],
        include_remote_india_search=False,
    )
    blocked_out = await blocked_collector.collect(blocked_settings)
    assert len(blocked_out) == 1
    assert not blocked_out[0].ok and "406" in (blocked_out[0].error or "")
    assert rl_calls == 2

    # Verify LinkedIn passes fetch_description=False to avoid synchronous per-card 429 scraping
    li_calls: list[dict] = []

    def li_scrape(**kwargs):
        li_calls.append(kwargs)
        return pd.DataFrame()

    li_col = JobSpyCollector(scrape_fn=li_scrape)
    li_settings = JobSpySourceSettings(
        sites=["linkedin"],
        boolean_query_groups=['("AI Engineer")'],
        boolean_supported_sites=["linkedin"],
        locations=["Bengaluru, Karnataka"],
        include_remote_india_search=False,
        fetch_description=True,
    )
    await li_col.collect(li_settings)
    assert li_calls and li_calls[0]["fetch_description"] is False


@pytest.mark.asyncio
async def test_jobspy_stops_after_non_consecutive_rate_limits() -> None:
    calls: list[str] = []

    def mixed_scrape(**kwargs):
        calls.append(kwargs["search_term"])
        idx = len(calls)
        if idx == 1:
            df = pd.DataFrame()
            df.attrs["errors"] = {"glassdoor": "response status code 403 (blocked: use a proxy)"}
            return df
        if idx == 2:
            return pd.DataFrame()
        if idx == 3:
            raise RuntimeError("response status code 403 (blocked: use a proxy)")
        return pd.DataFrame()

    collector = JobSpyCollector(scrape_fn=mixed_scrape)
    settings = JobSpySourceSettings(
        sites=["glassdoor"],
        boolean_query_groups=[
            '("AI Engineer")',
            '("ML Engineer")',
            '("GenAI Engineer")',
            '("Python Developer")',
        ],
        boolean_supported_sites=["glassdoor"],
        locations=["Bengaluru, Karnataka"],
        include_remote_india_search=False,
        max_queries_per_cycle_per_site={"glassdoor": 4},
        fetch_description=False,
    )
    out = await collector.collect(settings)
    assert len(out) == 1
    assert not out[0].ok and "403" in (out[0].error or "")
    assert len(calls) == 3


@pytest.mark.asyncio
async def test_rippling_smartrecruiters_prefetch_dedup_and_portal_ats() -> None:
    detail_calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/board/demo/jobs"):
            return httpx.Response(
                200,
                json=[
                    {
                        "uuid": "seen-1",
                        "name": "AI Engineer",
                        "url": "https://ats.rippling.com/demo/jobs/seen-1",
                        "workLocation": {"label": "Bengaluru, India"},
                    },
                    {
                        "uuid": "sr-senior",
                        "name": "Senior AI Engineer",
                        "url": "https://ats.rippling.com/demo/jobs/sr-senior",
                        "workLocation": {"label": "Bengaluru, India"},
                    },
                    {
                        "uuid": "fresh-1",
                        "name": "Applied AI Engineer",
                        "url": "https://ats.rippling.com/demo/jobs/fresh-1",
                        "workLocation": {"label": "Bengaluru, India"},
                    },
                ],
            )
        if "/board/demo/jobs/" in url:
            detail_calls.append(url)
            return httpx.Response(
                200,
                json={
                    "uuid": "fresh-1",
                    "name": "Applied AI Engineer",
                    "description": {"role": "<p>Build LLM agents with Python.</p>"},
                    "workLocations": ["Bengaluru, India"],
                    "createdOn": "2026-12-01T10:00:00Z",
                },
            )
        if "smartrecruiters.com/v1/companies/sr/postings?" in url:
            return httpx.Response(
                200,
                json={
                    "totalFound": 2,
                    "content": [
                        {
                            "id": "sr-known",
                            "name": "Python Engineer",
                            "location": {"city": "Bengaluru", "country": "India"},
                            "releasedDate": "2026-12-01T08:00:00Z",
                        },
                        {
                            "id": "sr-new",
                            "name": "Backend Engineer",
                            "location": {"city": "Chennai", "country": "India"},
                            "releasedDate": "2026-12-01T09:00:00Z",
                        },
                    ],
                },
            )
        if "smartrecruiters.com/v1/companies/sr/postings/sr-new" in url:
            detail_calls.append(url)
            return httpx.Response(
                200,
                json={
                    "jobAd": {"sections": {"jobDescription": {"text": "FastAPI services"}}}
                },
            )
        if "demo.darwinbox.in" in url:
            return httpx.Response(
                200,
                text="""
                <html><script type="application/ld+json">
                {"@type": "JobPosting", "title": "Graduate Engineer Trainee",
                 "url": "https://demo.darwinbox.in/jobs/get1",
                 "datePosted": "2026-12-01T09:00:00Z",
                 "jobLocation": {"address": {"addressLocality": "Coimbatore", "addressCountry": "India"}}}
                </script></html>
                """,
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rip_out = await RipplingCollector(detail_location_keywords=["bengaluru"]).collect(
            CompanyConfig(company="Demo", ats="rippling", board_token="demo"),
            client,
            known_external_ids={"seen-1"},
        )
        sr_out = await SmartRecruitersCollector(detail_location_keywords=["chennai", "bengaluru"]).collect(
            CompanyConfig(company="SRDemo", ats="smartrecruiters", board_token="sr"),
            client,
            known_external_ids={"sr-known"},
        )
        db_out = await PortalATSCollector("darwinbox").collect(
            CompanyConfig(company="DBDemo", ats="darwinbox", board_token="demo"),
            client,
        )

    assert rip_out.ok and len(rip_out.jobs) == 3
    fresh_rip = [j for j in rip_out.jobs if j.external_id == "fresh-1"][0]
    assert "LLM agents" in fresh_rip.description and fresh_rip.posted_at is not None
    assert sr_out.ok and len(sr_out.jobs) == 2
    # Only fresh-1 (Rippling) and sr-new (SmartRecruiters) should trigger detail fetches.
    assert len(detail_calls) == 2
    assert db_out.ok and len(db_out.jobs) == 1
    assert db_out.jobs[0].source == "darwinbox"


@pytest.mark.asyncio
async def test_free_sources_himalayas_wwr_unstop_challenges_and_telegram() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "himalayas.app" in url:
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "guid": "h-1",
                            "title": "AI Engineer",
                            "companyName": "HimaCorp",
                            "locationRestrictions": ["India"],
                            "pubDate": 1796112000,
                            "applicationLink": "https://himalayas.app/jobs/h-1",
                            "description": "<p>Python RAG</p>",
                        }
                    ]
                },
            )
        if "weworkremotely.com" in url:
            return httpx.Response(
                200,
                text="""<rss version="2.0"><channel><item>
                <title>WWRCo: Backend Python Engineer</title>
                <link>https://weworkremotely.com/remote-jobs/1</link>
                <region>Anywhere in the World</region>
                <pubDate>Tue, 01 Dec 2026 08:00:00 +0000</pubDate>
                <description>FastAPI microservices</description>
                </item></channel></rss>""",
            )
        if "hasjob.co" in url:
            return httpx.Response(
                200,
                text="""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
                <id>has-1</id>
                <title>Python Developer at StartupCo, Bengaluru</title>
                <link href="https://hasjob.co/has-1"/>
                <published>2026-12-01T08:00:00Z</published>
                </entry></feed>""",
            )
        if "unstop.com" in url:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "data": [
                            {
                                "id": 901,
                                "title": "Associate Software Engineer",
                                "organisation": {"name": "UnstopCo"},
                                "seo_url": "https://unstop.com/jobs/ase-901",
                                "approved_date": "2026-12-01 10:00:00 GMT+0530",
                                "updated_at": "2026-12-01T12:00:00+05:30",
                                "jobDetail": {"locations": ["Bengaluru"], "min_experience": 1, "max_experience": 3},
                            }
                        ]
                    }
                },
            )
        if "hackerearth.com" in url:
            return httpx.Response(
                200,
                json={
                    "response": [
                        {
                            "title": "SDE Hiring Challenge",
                            "challenge_type": "HIRING",
                            "url": "https://www.hackerearth.com/challenges/hiring/sde/",
                            "start_timestamp": "2026-12-01T06:00:00+00:00",
                        },
                        {
                            "title": "Weekend Competitive Contest",
                            "challenge_type": "COMPETITIVE",
                            "url": "https://www.hackerearth.com/challenges/comp/1/",
                        },
                    ]
                },
            )
        if "hackerrank.com" in url:
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "id": 77,
                            "name": "India AI Hiring Sprint",
                            "slug": "india-ai-hiring",
                            "organization_name": "HRCorp",
                            "india_codesprint": True,
                            "created_at": "2026-12-01T07:00:00Z",
                        }
                    ]
                },
            )
        if "t.me/s/fresheroffcampus" in url:
            return httpx.Response(
                200,
                text="""
                <div class="tgme_widget_message" data-post="fresheroffcampus/99">
                  <div class="tgme_widget_message_text">
                    👨‍💻<br/>
                    AcmeLabs is hiring Associate Software Engineer<br/>
                    Location: Bengaluru<br/>
                    Apply: <a href="https://acmelabs.com/careers/ase">https://acmelabs.com/careers/ase</a><br/>
                    Join our WhatsApp group: <a href="https://chat.whatsapp.com/abc">join</a>
                  </div>
                  <time datetime="2026-12-01T09:00:00+00:00"></time>
                </div>
                """,
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        hima = await HimalayasCollector().collect(client)
        wwr = await WeWorkRemotelyCollector().collect(client)
        hj = await HasJobCollector().collect(client)
        uns = await UnstopCollector().collect(client, search_terms=("software",))
        chal = await CodingChallengesCollector().collect(client)
        tg = await TelegramChannelsCollector().collect(["fresheroffcampus"], client)

    assert hima.ok and len(hima.jobs) == 1
    assert wwr.ok and wwr.jobs[0].company == "WWRCo"
    assert hj.ok and hj.jobs[0].company == "StartupCo"
    assert uns.ok and uns.jobs[0].posted_at is not None and uns.jobs[0].updated_at is not None
    assert len(chal) == 2 and len(chal[0].jobs) == 1 and len(chal[1].jobs) == 1
    assert len(tg) == 1 and len(tg[0].jobs) == 1
    assert tg[0].jobs[0].title == "Associate Software Engineer"
    assert tg[0].jobs[0].company == "AcmeLabs"
    assert tg[0].jobs[0].apply_url == "https://acmelabs.com/careers/ase"


@pytest.mark.asyncio
async def test_greenhouse_dates_preferred_experience_and_baseline_new_id_detection() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": 1001,
                        "title": "Applied AI Engineer",
                        "absolute_url": "https://boards.greenhouse.io/demo/jobs/1001",
                        "location": {"name": "Bengaluru, India"},
                        "first_published": None,
                        "updated_at": "2026-12-01T10:00:00Z",
                        "content": "Requirements: 2-5 years experience required. 4+ years preferred.",
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        out = await GreenhouseCollector().collect(
            CompanyConfig(company="Demo", ats="greenhouse", board_token="demo"),
            client,
        )

    # updated_at must NOT masquerade as posted_at
    assert out.ok and out.jobs[0].posted_at is None and out.jobs[0].updated_at == "2026-12-01T10:00:00Z"

    normalizer = JobNormalizer()
    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    rec = normalizer.normalize(out.jobs[0], seen_at=now)
    assert rec.experience_min == 2.0 and rec.experience_max == 5.0
    assert rec.preferred_experience_min == 4.0

    # Baseline scan marks undated job as unknown; strict freshness rejects missing posted_at
    dedup = Deduplicator()
    res1 = dedup.process_batch([rec])
    assert len(res1.new_jobs) == 1
    assert res1.new_jobs[0].date_confidence == "unknown"
    assert res1.new_jobs[0].is_newly_discovered_id is False

    prefs = SearchPreferences(
        experience_max_years=2.5,
        primary_locations=["Bengaluru"],
        target_roles=["Applied AI Engineer"],
    )
    rf = RuleFilter(prefs)
    decision = rf.evaluate(res1.new_jobs[0], reference_time=now)
    assert not decision.passed and decision.rejected_by == "freshness"

    # Fresh 2-5y required + 4+ years preferred MUST PASS for 2.5y candidate
    fresh_pref = normalizer.normalize(
        RawJob(
            external_id="1001b",
            title="Applied AI Engineer",
            company="Demo",
            location="Bengaluru, India",
            source="greenhouse",
            job_url="https://boards.greenhouse.io/demo/jobs/1001b",
            description="Requirements: 2-5 years experience required. 4+ years preferred.",
            posted_at=(now - timedelta(hours=2)).isoformat(),
        ),
        seen_at=now,
    )
    assert rf.evaluate(fresh_pref, reference_time=now).passed is True

    # Mandatory 3+ years must still be REJECTED for 2.5y candidate
    fresh_3yr = normalizer.normalize(
        RawJob(
            external_id="1001c",
            title="Applied AI Engineer",
            company="Demo",
            location="Bengaluru, India",
            source="greenhouse",
            job_url="https://boards.greenhouse.io/demo/jobs/1001c",
            description="Minimum 3 years experience required.",
            posted_at=(now - timedelta(hours=2)).isoformat(),
        ),
        seen_at=now,
    )
    dec_3yr = rf.evaluate(fresh_3yr, reference_time=now)
    assert not dec_3yr.passed and dec_3yr.rejected_by == "experience"

    # Subsequent scan from persisted baseline detects new ID as baseline_new_id
    dedup2 = Deduplicator(dedup.export_index())
    new_undated = normalizer.normalize(
        RawJob(
            external_id="1002",
            title="Applied AI Engineer",
            company="Demo",
            location="Bengaluru, India",
            source="greenhouse",
            job_url="https://boards.greenhouse.io/demo/jobs/1002",
        ),
        seen_at=now,
    )
    res2 = dedup2.process_batch([new_undated])
    assert len(res2.new_jobs) == 1
    assert res2.new_jobs[0].is_newly_discovered_id is True
    assert res2.new_jobs[0].date_confidence == "baseline_new_id"


@pytest.mark.asyncio
async def test_scheduler_overlap_guard_adaptive_intervals_and_metrics_api(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "companies.json").write_text("[]", encoding="utf-8")
    (config_dir / "preferences.json").write_text("{}", encoding="utf-8")
    (config_dir / "sources.json").write_text(
        json.dumps(
            {
                "scheduler": {
                    "adaptive_scheduling": True,
                    "high_priority_interval_seconds": 300,
                    "min_adaptive_interval_seconds": 180,
                    "max_adaptive_interval_seconds": 900,
                }
            }
        ),
        encoding="utf-8",
    )

    settings = Settings(
        base_dir=tmp_path,
        config_dir=config_dir,
        data_dir=tmp_path / "data",
        raw_data_dir=tmp_path / "data" / "raw",
        logs_dir=tmp_path / "logs",
        backups_dir=tmp_path / "backups",
        resumes_dir=tmp_path / "resumes",
        companies_file=config_dir / "companies.json",
        preferences_file=config_dir / "preferences.json",
        sources_file=config_dir / "sources.json",
        jobs_file=tmp_path / "data" / "jobs.jsonl",
        relevant_jobs_file=tmp_path / "data" / "relevant_jobs.jsonl",
        seen_jobs_file=tmp_path / "data" / "seen_jobs.json",
        source_state_file=tmp_path / "data" / "source_state.json",
        failed_jobs_file=tmp_path / "data" / "failed_jobs.jsonl",
        evaluations_file=tmp_path / "data" / "evaluations.jsonl",
        applications_file=tmp_path / "data" / "applications.jsonl",
        notifications_file=tmp_path / "data" / "notifications.jsonl",
        pending_ai_file=tmp_path / "data" / "pending_ai.jsonl",
        search_metrics_file=tmp_path / "data" / "search_metrics.json",
        search_runs_file=tmp_path / "data" / "search_runs.jsonl",
    )
    engine = JobHunterEngine(settings)
    sched = JobHunterScheduler(engine)
    sched._base_intervals = {"ats_high_priority": 300}
    sched._current_intervals = {"ats_high_priority": 300}

    # Verify overlap guard skips concurrent identical search runs
    ran = 0

    async def slow_job():
        nonlocal ran
        ran += 1
        await asyncio.sleep(0.05)
        return {"relevant_count": 0}

    r1, r2 = await asyncio.gather(
        sched._run_guarded("ats_high_priority", slow_job),
        sched._run_guarded("ats_high_priority", slow_job),
    )
    assert ran == 1 and (r1 is None or r2 is None)

    # Verify adaptive intervals contract on high yield and back off after 2 zero-yield cycles
    assert sched.compute_next_interval("ats_high_priority", {"relevant_count": 5}) == 225
    assert sched.compute_next_interval("ats_high_priority", {"relevant_count": 0}) == 300
    assert sched.compute_next_interval("ats_high_priority", {"relevant_count": 0}) == 375

    # Verify SearchMetricsManager persistence & /api/system/metrics endpoint
    await engine.metrics_manager.record_cycle(
        timestamp=datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc),
        duration_seconds=12.5,
        targets_succeeded=5,
        targets_failed=1,
        raw_collected=100,
        new_unique=40,
        duplicates_skipped=60,
        eligible_count=6,
        http_requests=14,
        avg_discovery_latency_hours=2.5,
        per_source_stats={
            "greenhouse": {
                "runs": 4,
                "failures": 0,
                "raw_jobs": 80,
                "new_unique": 30,
                "eligible_jobs": 5,
                "duplicates_skipped": 50,
                "http_requests": 4,
                "duration_seconds": 3.0,
                "latency_sample_count": 5,
                "latency_sum_hours": 10.0,
            }
        },
        query_stats={"AI Engineer": {"runs": 1, "failures": 0, "raw_jobs": 20, "new_unique": 10, "eligible_jobs": 3}},
    )
    app = create_app(engine)
    client = TestClient(app)
    resp = client.get("/api/system/metrics")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["total_runs"] == 1
    assert payload["last_run"]["duplicate_rate_pct"] == 60.0
    assert payload["last_run"]["failure_rate_pct"] == 16.67
    assert payload["top_queries"][0]["query"] == "AI Engineer"


@pytest.mark.asyncio
async def test_jobs_api_returns_site_date_and_sorts_day_by_priority(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "companies.json").write_text("[]", encoding="utf-8")
    (config_dir / "preferences.json").write_text("{}", encoding="utf-8")
    (config_dir / "sources.json").write_text("{}", encoding="utf-8")

    settings = Settings(
        base_dir=tmp_path,
        config_dir=config_dir,
        data_dir=tmp_path / "data",
        raw_data_dir=tmp_path / "data" / "raw",
        logs_dir=tmp_path / "logs",
        backups_dir=tmp_path / "backups",
        resumes_dir=tmp_path / "resumes",
        companies_file=config_dir / "companies.json",
        preferences_file=config_dir / "preferences.json",
        sources_file=config_dir / "sources.json",
        jobs_file=tmp_path / "data" / "jobs.jsonl",
        relevant_jobs_file=tmp_path / "data" / "relevant_jobs.jsonl",
        seen_jobs_file=tmp_path / "data" / "seen_jobs.json",
        source_state_file=tmp_path / "data" / "source_state.json",
        failed_jobs_file=tmp_path / "data" / "failed_jobs.jsonl",
        evaluations_file=tmp_path / "data" / "evaluations.jsonl",
        applications_file=tmp_path / "data" / "applications.jsonl",
        notifications_file=tmp_path / "data" / "notifications.jsonl",
        pending_ai_file=tmp_path / "data" / "pending_ai.jsonl",
    )
    settings.ensure_directories()
    engine = JobHunterEngine(settings)

    day1_utc = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    day2_utc = datetime(2026, 12, 2, 6, 0, tzinfo=timezone.utc)

    jobs = [
        JobRecord(
            job_id="d1-high",
            external_id="1",
            title="AI Engineer Day 1",
            company="OldHigh",
            location="Bengaluru",
            source="greenhouse",
            job_url="https://boards.greenhouse.io/demo/jobs/1",
            first_seen_at=day1_utc,
            last_seen_at=day1_utc,
        ),
        JobRecord(
            job_id="d2-med",
            external_id="2",
            title="Python Engineer Day 2",
            company="NewMed",
            location="Chennai",
            source="unstop",
            job_url="https://unstop.com/jobs/python-2",
            first_seen_at=day2_utc,
            last_seen_at=day2_utc,
        ),
        JobRecord(
            job_id="d2-exc",
            external_id="3",
            title="LLM Engineer Day 2",
            company="NewExc",
            location="Bengaluru",
            source="jobspy_indeed",
            job_url="https://in.indeed.com/viewjob?jk=3",
            first_seen_at=day2_utc,
            last_seen_at=day2_utc,
        ),
    ]
    await engine.repository.append_jobs(jobs)
    await engine.repository.append_relevant_jobs([RelevantJobRecord(job=j) for j in jobs])
    await engine.repository.append_evaluations(
        [
            EvaluatedJobRecord(
                job_id="d1-high",
                title="AI Engineer Day 1",
                company="OldHigh",
                source="greenhouse",
                job_url="https://boards.greenhouse.io/demo/jobs/1",
                evaluated_at=day1_utc,
                evaluation=AIEvaluationResult(
                    eligible=True,
                    match_score=88,
                    priority="high",
                    experience_match=True,
                    mandatory_requirements_met=True,
                    reason="Strong fit",
                    recommendation="APPLY",
                ),
            ),
            EvaluatedJobRecord(
                job_id="d2-med",
                title="Python Engineer Day 2",
                company="NewMed",
                source="unstop",
                job_url="https://unstop.com/jobs/python-2",
                evaluated_at=day2_utc,
                evaluation=AIEvaluationResult(
                    eligible=True,
                    match_score=72,
                    priority="medium",
                    experience_match=True,
                    mandatory_requirements_met=True,
                    reason="Good fit",
                    recommendation="REVIEW",
                ),
            ),
            EvaluatedJobRecord(
                job_id="d2-exc",
                title="LLM Engineer Day 2",
                company="NewExc",
                source="jobspy_indeed",
                job_url="https://in.indeed.com/viewjob?jk=3",
                evaluated_at=day2_utc,
                evaluation=AIEvaluationResult(
                    eligible=True,
                    match_score=93,
                    priority="excellent",
                    experience_match=True,
                    mandatory_requirements_met=True,
                    reason="Top match",
                    recommendation="APPLY",
                ),
            ),
        ]
    )

    client = TestClient(create_app(engine))
    resp = client.get("/api/jobs?relevant_only=true")
    assert resp.status_code == 200
    data = resp.json()
    assert data["available_dates"] == ["2026-12-02", "2026-12-01"]
    assert [row["job_id"] for row in data["items"]] == ["d2-exc", "d2-med", "d1-high"]
    assert data["items"][0]["discovered_site"] == "in.indeed.com"
    assert data["items"][0]["portal_name"] == "Indeed"
    assert data["items"][1]["discovered_site"] == "unstop.com"
    assert data["items"][1]["portal_name"] == "Unstop"
    assert data["items"][2]["discovered_date"] == "2026-12-01"
    assert data["items"][2]["portal_name"] == "Greenhouse"

    source_labels = {src["value"]: src["label"] for src in data["available_sources"]}
    assert source_labels["jobspy_indeed"] == "Indeed"
    assert source_labels["unstop"] == "Unstop"

    day1_only = client.get("/api/jobs?relevant_only=true&discovered_date=2026-12-01")
    assert day1_only.status_code == 200
    assert [row["job_id"] for row in day1_only.json()["items"]] == ["d1-high"]

    indeed_only = client.get("/api/jobs?relevant_only=true&source=jobspy_indeed")
    assert indeed_only.status_code == 200
    assert [row["job_id"] for row in indeed_only.json()["items"]] == ["d2-exc"]

    overview = client.get("/api/system/overview")
    assert overview.status_code == 200
    daily = {row["date"]: row for row in overview.json()["daily_summary"]}
    assert daily["2026-12-02"]["relevant_count"] == 2
    assert daily["2026-12-02"]["total_discovered"] >= 2
    assert any(p["portal"] == "Indeed" and p["count"] >= 1 for p in daily["2026-12-02"]["portals"])
    assert daily["2026-12-01"]["relevant_count"] == 1

    # Clicking Apply marks row visited persistently while keeping status intact.
    visit_resp = client.post("/api/jobs/d2-exc/visit")
    assert visit_resp.status_code == 200
    assert visit_resp.json()["visited_at"] is not None
    assert visit_resp.json()["status"] == "new"

    # Saving preserves visited_at and visited filters / newest sort behave properly.
    save_resp = client.post("/api/jobs/d2-exc/status", json={"status": "saved"})
    assert save_resp.status_code == 200
    assert save_resp.json()["visited_at"] is not None

    visited_only = client.get("/api/jobs?relevant_only=true&visited=visited")
    assert visited_only.status_code == 200
    assert [row["job_id"] for row in visited_only.json()["items"]] == ["d2-exc"]
    assert visited_only.json()["items"][0]["visited"] is True

    unvisited_only = client.get("/api/jobs?relevant_only=true&visited=unvisited")
    assert unvisited_only.status_code == 200
    assert [row["job_id"] for row in unvisited_only.json()["items"]] == ["d2-med", "d1-high"]

    newest_sort = client.get("/api/jobs?relevant_only=true&sort=newest")
    assert newest_sort.status_code == 200
    assert newest_sort.json()["items"][0]["discovered_date"] == "2026-12-02"


@pytest.mark.asyncio
async def test_ai_requirements_tracker_collects_ai_jobs_and_missing_skills(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "companies.json").write_text("[]", encoding="utf-8")
    (config_dir / "preferences.json").write_text("{}", encoding="utf-8")
    (config_dir / "sources.json").write_text("{}", encoding="utf-8")

    settings = Settings(
        base_dir=tmp_path,
        config_dir=config_dir,
        data_dir=tmp_path / "data",
        raw_data_dir=tmp_path / "data" / "raw",
        logs_dir=tmp_path / "logs",
        backups_dir=tmp_path / "backups",
        resumes_dir=tmp_path / "resumes",
        companies_file=config_dir / "companies.json",
        preferences_file=config_dir / "preferences.json",
        sources_file=config_dir / "sources.json",
        jobs_file=tmp_path / "data" / "jobs.jsonl",
        relevant_jobs_file=tmp_path / "data" / "relevant_jobs.jsonl",
        seen_jobs_file=tmp_path / "data" / "seen_jobs.json",
        source_state_file=tmp_path / "data" / "source_state.json",
        failed_jobs_file=tmp_path / "data" / "failed_jobs.jsonl",
        evaluations_file=tmp_path / "data" / "evaluations.jsonl",
        applications_file=tmp_path / "data" / "applications.jsonl",
        notifications_file=tmp_path / "data" / "notifications.jsonl",
        pending_ai_file=tmp_path / "data" / "pending_ai.jsonl",
    )
    settings.ensure_directories()
    engine = JobHunterEngine(settings)
    profile = CandidateProfile(
        headline="GenAI Engineer",
        skills=["Python", "FastAPI", "Retrieval-Augmented Generation (RAG)"],
    )
    now = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
    jobs = [
        JobRecord(
            job_id="ai-1",
            external_id="ai-1",
            title="Applied AI Engineer",
            company="AIStartup",
            location="Bengaluru",
            description="Must have Python, LangGraph, PyTorch, and vLLM inference experience.",
            experience_min=2,
            source="greenhouse",
            job_url="https://boards.greenhouse.io/ai/jobs/1",
            first_seen_at=now,
            last_seen_at=now,
        ),
        JobRecord(
            job_id="non-ai",
            external_id="non-ai",
            title="Account Executive",
            company="SalesCo",
            description="Enterprise SaaS sales",
            source="lever",
            job_url="https://jobs.lever.co/sales/1",
            first_seen_at=now,
            last_seen_at=now,
        ),
    ]
    report = await engine.ai_requirements_tracker.update(
        jobs=jobs,
        profile=profile,
        tz_name="Asia/Kolkata",
    )
    assert report["total_ai_jobs_analyzed"] == 1
    assert "RAG" in report["resume_skills_detected"]
    missing_names = [x["skill"] for x in report["top_missing_skills_to_learn"]]
    assert "LangGraph" in missing_names and "PyTorch" in missing_names and "vLLM" in missing_names
    assert "Python" not in missing_names

    client = TestClient(create_app(engine))
    api_resp = client.get("/api/system/ai-requirements")
    assert api_resp.status_code == 200
    assert api_resp.json()["total_ai_jobs_analyzed"] == 1


@pytest.mark.asyncio
async def test_ai_requirements_tracker_focuses_on_applied_ai_and_python_dev(tmp_path: Path) -> None:
    from processing.ai_requirements_tracker import is_ai_engineer_role

    assert is_ai_engineer_role("Applied AI Engineer")
    assert is_ai_engineer_role("Python Developer")
    assert is_ai_engineer_role("Forward Deployed Engineer - AI")
    assert not is_ai_engineer_role("Computer Vision Engineer")
    assert not is_ai_engineer_role("Technical Recruiter")

    fm = FileManager()
    out_file = tmp_path / "ai_reqs.json"
    # Seed a legacy Computer Vision entry that should be pruned on update.
    await fm.write_json_atomic(
        out_file,
        {
            "jobs": [
                {
                    "job_id": "legacy-cv",
                    "title": "Computer Vision Engineer",
                    "company": "OldCo",
                    "skills_asked": ["PyTorch"],
                }
            ]
        },
    )
    tracker = AIRequirementsTracker(fm, out_file)
    now = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)
    profile = CandidateProfile(
        headline="Applied AI Engineer | Python & LLM Systems",
        skills=["Python", "FastAPI", "LangGraph", "MCP", "PostgreSQL", "pgvector", "RLHF Evaluation"],
    )
    report = await tracker.update(
        jobs=[
            JobRecord(
                job_id="py-1",
                external_id="py-1",
                title="Python Developer",
                company="BackendCo",
                description="Python, FastAPI, PostgreSQL, Redis, Docker, Fine-tuning with LoRA.",
                source="greenhouse",
                job_url="https://boards.greenhouse.io/backend/1",
                first_seen_at=now,
                last_seen_at=now,
            ),
            JobRecord(
                job_id="cv-1",
                external_id="cv-1",
                title="Computer Vision Engineer",
                company="VisionCo",
                description="OpenCV and CUDA pipelines.",
                source="lever",
                job_url="https://jobs.lever.co/vision/1",
                first_seen_at=now,
                last_seen_at=now,
            ),
        ],
        profile=profile,
        tz_name="Asia/Kolkata",
    )
    assert report["total_ai_jobs_analyzed"] == 1
    assert "Fine-tuning" not in report["resume_skills_detected"]
    missing = [x["skill"] for x in report["top_missing_skills_to_learn"]]
    assert "Redis" in missing and "Fine-tuning" in missing
    assert "FastAPI" not in missing


@pytest.mark.asyncio
async def test_jobspy_deep_pagination_early_stop_and_rotation() -> None:
    calls: list[dict] = []

    def fake_scrape_jobs(**kwargs):
        calls.append(kwargs)
        offset = int(kwargs.get("offset") or 0)
        wanted = int(kwargs.get("results_wanted") or 2)
        if offset == 0:
            rows = [
                {
                    "id": f"j-{idx}",
                    "title": "AI Engineer",
                    "company": "DeepCo",
                    "location": "Bengaluru",
                    "job_url": f"https://indeed.com/viewjob?jk=j-{idx}",
                    "date_posted": "2026-12-02",
                }
                for idx in range(wanted)
            ]
        else:
            rows = [
                {
                    "id": "j-p2-0",
                    "title": "LLM Engineer",
                    "company": "DeepCo",
                    "location": "Bengaluru",
                    "job_url": "https://indeed.com/viewjob?jk=j-p2-0",
                    "date_posted": "2026-12-02",
                }
            ]
        return pd.DataFrame(rows)

    collector = JobSpyCollector(scrape_fn=fake_scrape_jobs)
    settings = JobSpySourceSettings(
        sites=["indeed"],
        boolean_query_groups=['("AI Engineer")', '("LLM Engineer")', '("GenAI Engineer")'],
        boolean_supported_sites=["indeed"],
        locations=["Bengaluru"],
        include_remote_india_search=False,
        results_wanted=2,
        results_wanted_per_site={"indeed": 2},
        max_pages_per_site={"indeed": 3},
        max_queries_per_cycle_per_site={"indeed": 1},
    )

    out_run0 = await collector.collect(settings, rotation_runs={"indeed": 0})
    out_run1 = await collector.collect(settings, rotation_runs={"indeed": 1})

    assert len(out_run0) == 1 and out_run0[0].ok
    # Run 0 gets page 1 (offset 0, 2 rows -> triggers page 2) then stops early on page 2 (< wanted).
    run0_offsets = [c.get("offset", 0) for c in calls[:2]]
    assert run0_offsets == [0, 2]
    # Rotation selects query 0 on run 0 and query 1 on run 1.
    assert calls[0]["search_term"] == '("AI Engineer")'
    assert calls[2]["search_term"] == '("LLM Engineer")'
    assert len(out_run1) == 1 and out_run1[0].ok


@pytest.mark.asyncio
async def test_hn_hiring_repository_cache_and_priority_rebalance(tmp_path: Path) -> None:
    from collectors.aggregators import HNHiringCollector

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "author_whoishiring" in url:
            return httpx.Response(200, json={"hits": [{"objectID": "4242"}]})
        return httpx.Response(
            200,
            json={
                "hits": [
                    {
                        "objectID": "9001",
                        "created_at": "2026-12-02T05:00:00Z",
                        "comment_text": "IndiaAI | Applied AI Engineer | Bengaluru, India (Remote OK) <a href='https://indiaai.example/jobs/1'>Apply</a>",
                    },
                    {
                        "objectID": "9002",
                        "created_at": "2026-12-02T05:00:00Z",
                        "comment_text": "USCorp | Backend Engineer | San Francisco, CA only",
                    },
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        hn_out = await HNHiringCollector().collect(client)

    assert hn_out.ok
    assert len(hn_out.jobs) == 1
    assert hn_out.jobs[0].company == "IndiaAI"
    assert hn_out.jobs[0].title == "Applied AI Engineer"

    # Repository caching + priority rebalancing verification
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    companies_payload = [
        {
            "company": "IndiaCorp",
            "website": "https://indiacorp.in",
            "ats": "greenhouse",
            "board_token": "indiacorp",
            "enabled": True,
            "priority": "medium",
            "check_interval_seconds": 900,
        },
        {
            "company": "USOnlyCorp",
            "website": "https://usonly.com",
            "ats": "ashby",
            "board_token": "usonly",
            "enabled": True,
            "priority": "high",
            "check_interval_seconds": 300,
        },
    ]
    (config_dir / "companies.json").write_text(json.dumps(companies_payload), encoding="utf-8")
    (config_dir / "preferences.json").write_text("{}", encoding="utf-8")
    (config_dir / "sources.json").write_text("{}", encoding="utf-8")

    settings = Settings(
        base_dir=tmp_path,
        config_dir=config_dir,
        data_dir=tmp_path / "data",
        raw_data_dir=tmp_path / "data" / "raw",
        logs_dir=tmp_path / "logs",
        backups_dir=tmp_path / "backups",
        resumes_dir=tmp_path / "resumes",
        companies_file=config_dir / "companies.json",
        preferences_file=config_dir / "preferences.json",
        sources_file=config_dir / "sources.json",
        jobs_file=tmp_path / "data" / "jobs.jsonl",
        relevant_jobs_file=tmp_path / "data" / "relevant_jobs.jsonl",
        evaluations_file=tmp_path / "data" / "evaluations.jsonl",
        applications_file=tmp_path / "data" / "applications.jsonl",
        notifications_file=tmp_path / "data" / "notifications.jsonl",
        pending_ai_file=tmp_path / "data" / "pending_ai.jsonl",
        seen_jobs_file=tmp_path / "data" / "seen_jobs.json",
        source_state_file=tmp_path / "data" / "source_state.json",
        failed_jobs_file=tmp_path / "data" / "failed_jobs.jsonl",
        ai_requirements_file=tmp_path / "data" / "ai_engineer_requirements.json",
    )
    settings.ensure_directories()
    engine = JobHunterEngine(settings)
    now = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
    seed_jobs = [
        JobRecord(
            job_id="in-1",
            external_id="in-1",
            title="AI Engineer",
            company="IndiaCorp",
            location="Bengaluru, India",
            source="greenhouse",
            job_url="https://boards.greenhouse.io/indiacorp/jobs/1",
            first_seen_at=now,
            last_seen_at=now,
        )
    ] + [
        JobRecord(
            job_id=f"us-{i}",
            external_id=f"us-{i}",
            title="Sales",
            company="USOnlyCorp",
            location="New York, USA",
            source="ashby",
            job_url=f"https://jobs.ashbyhq.com/usonly/{i}",
            first_seen_at=now,
            last_seen_at=now,
        )
        for i in range(26)
    ]
    await engine.repository.append_jobs(seed_jobs)
    first_load = engine.repository.load_jobs()
    second_load = engine.repository.load_jobs()
    assert len(first_load) == len(second_load) == 27

    rebal = await engine.rebalance_company_priorities()
    assert rebal == {"promoted": 1, "demoted": 1}
    updated = json.loads((config_dir / "companies.json").read_text(encoding="utf-8"))
    by_name = {c["company"]: c for c in updated}
    assert by_name["IndiaCorp"]["priority"] == "high"
    assert by_name["USOnlyCorp"]["priority"] == "low"


@pytest.mark.asyncio
async def test_level2_and_3_python_org_undated_ats_compaction_and_query_yield(tmp_path: Path) -> None:
    from collectors.aggregators import PythonOrgCollector
    from discovery.endpoint_validator import _has_india_or_remote_presence

    # 1. Python.org RSS parsing
    rss_xml = """<rss version="2.0"><channel><item>
    <title>AI Python Engineer, PyIndia Labs (Bengaluru, India)</title>
    <link>https://www.python.org/jobs/7777/</link>
    <pubDate>Tue, 02 Dec 2026 07:00:00 +0000</pubDate>
    <description>FastAPI, RAG and LLM services</description>
    </item></channel></rss>"""

    def rss_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=rss_xml)

    async with httpx.AsyncClient(transport=httpx.MockTransport(rss_handler)) as client:
        py_out = await PythonOrgCollector().collect(client)
    assert py_out.ok and len(py_out.jobs) == 1
    assert py_out.jobs[0].company == "PyIndia Labs"
    assert "Bengaluru" in (py_out.jobs[0].location or "")

    # 2. Validator distinguishes US-only remote vs India/global-remote
    assert _has_india_or_remote_presence([{"location": "Remote - United States", "isRemote": True}]) is False
    assert _has_india_or_remote_presence([{"location": "Bengaluru, India"}]) is True

    # 3. Query-yield prioritization puts higher-yield & untested queries ahead of 0%-yield ones
    calls: list[str] = []

    def yield_scrape(**kwargs):
        calls.append(kwargs["search_term"])
        return pd.DataFrame()

    col = JobSpyCollector(scrape_fn=yield_scrape)
    js_settings = JobSpySourceSettings(
        sites=["indeed"],
        boolean_query_groups=['("ZeroYield")', '("TopYield")', '("FreshUntested")'],
        boolean_supported_sites=["indeed"],
        locations=["Bengaluru"],
        include_remote_india_search=False,
    )
    await col.collect(js_settings, query_yields={'("ZeroYield")': 0.0, '("TopYield")': 18.5})
    assert calls[0] == '("TopYield")'
    assert calls[-1] == '("ZeroYield")'

    # 4. Undated ATS post-baseline new ID tracking + repository compaction
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "companies.json").write_text("[]", encoding="utf-8")
    (config_dir / "preferences.json").write_text(
        json.dumps({"require_posted_at_for_career_pages": True, "enforce_freshness": True}),
        encoding="utf-8",
    )
    (config_dir / "sources.json").write_text("{}", encoding="utf-8")

    settings = Settings(
        base_dir=tmp_path,
        config_dir=config_dir,
        data_dir=tmp_path / "data",
        raw_data_dir=tmp_path / "data" / "raw",
        logs_dir=tmp_path / "logs",
        backups_dir=tmp_path / "backups",
        resumes_dir=tmp_path / "resumes",
        companies_file=config_dir / "companies.json",
        preferences_file=config_dir / "preferences.json",
        sources_file=config_dir / "sources.json",
        jobs_file=tmp_path / "data" / "jobs.jsonl",
        relevant_jobs_file=tmp_path / "data" / "relevant_jobs.jsonl",
        undated_new_jobs_file=tmp_path / "data" / "undated_new_jobs.jsonl",
        evaluations_file=tmp_path / "data" / "evaluations.jsonl",
        applications_file=tmp_path / "data" / "applications.jsonl",
        notifications_file=tmp_path / "data" / "notifications.jsonl",
        pending_ai_file=tmp_path / "data" / "pending_ai.jsonl",
        seen_jobs_file=tmp_path / "data" / "seen_jobs.json",
        source_state_file=tmp_path / "data" / "source_state.json",
        failed_jobs_file=tmp_path / "data" / "failed_jobs.jsonl",
        ai_requirements_file=tmp_path / "data" / "ai_engineer_requirements.json",
    )
    settings.ensure_directories()
    engine = JobHunterEngine(settings)

    old_ts = datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc)
    now_ts = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
    baseline_job = JobRecord(
        job_id="db-base",
        external_id="db-1",
        title="Backend Engineer",
        company="DarwinDemo",
        location="Bengaluru, India",
        source="darwinbox",
        job_url="https://demo.darwinbox.in/jobs/1",
        description="A" * 800,
        posted_at=None,
        first_seen_at=old_ts,
        last_seen_at=old_ts,
    )
    protected_job = JobRecord(
        job_id="db-new",
        external_id="db-2",
        title="Applied AI Engineer",
        company="DarwinDemo",
        location="Bengaluru, India",
        source="darwinbox",
        job_url="https://demo.darwinbox.in/jobs/2",
        description="B" * 800,
        posted_at=None,
        date_confidence="baseline_new_id",
        is_newly_discovered_id=True,
        first_seen_at=now_ts,
        last_seen_at=now_ts,
    )
    await engine.repository.append_jobs([baseline_job, protected_job])
    await engine.repository.append_undated_new_jobs(
        [RelevantJobRecord(job=protected_job, matched_reasons=["Role match"], warnings=["Undated ATS"])]
    )

    comp_stats = await engine.repository.compact_irrelevant_descriptions(
        keep_days=3, max_stub_chars=120, reference_time=now_ts
    )
    assert comp_stats == {"compacted": 1, "total": 2}
    reloaded = {j.job_id: j for j in engine.repository.load_jobs()}
    assert "[compacted]" in reloaded["db-base"].description
    assert reloaded["db-new"].description == "B" * 800

    client = TestClient(create_app(engine))
    with_undated = client.get("/api/jobs?relevant_only=true&include_undated=true")
    assert [r["job_id"] for r in with_undated.json()["items"]] == ["db-new"]
    assert with_undated.json()["items"][0]["is_undated_new"] is True

    without_undated = client.get("/api/jobs?relevant_only=true&include_undated=false")
    assert without_undated.json()["items"] == []

    # 5. Rate-limit cooldown skips failing 429/406 targets until cooldown window expires
    recent_err = {
        "status": "failing",
        "consecutive_failures": 3,
        "last_error": "Client error '429 Too Many Requests'",
        "last_run_at": (now_ts - timedelta(minutes=10)).isoformat(),
    }
    expired_err = {
        "status": "failing",
        "consecutive_failures": 3,
        "last_error": "response status code 406 (recaptcha required)",
        "last_run_at": (now_ts - timedelta(minutes=75)).isoformat(),
    }
    assert engine._in_rate_limit_cooldown(recent_err, now=now_ts, cooldown_seconds=2700) is True
    assert engine._in_rate_limit_cooldown(expired_err, now=now_ts, cooldown_seconds=3600) is False


@pytest.mark.asyncio
async def test_strict_experience_and_abroad_region_tabs(tmp_path: Path) -> None:
    """Verify glued/colon/qualifier experience leaks are rejected and India vs Abroad tabs isolate cleanly."""
    now_ts = datetime.now(timezone.utc)
    normalizer = JobNormalizer()
    prefs = SearchPreferences(
        target_roles=["AI Engineer", "Software Engineer"],
        experience_min_years=0.0,
        experience_max_years=2.5,
        primary_locations=["Bengaluru", "Chennai", "India", "Remote"],
        freshness_hours=72,
    )
    india_filter = RuleFilter(prefs, region="india")
    abroad_filter = RuleFilter(prefs, region="abroad")

    # 1. Experience extraction & strict <= 2.5 rejection for Glencore / Maersk / Stripe patterns
    raw_glued = RawJob(
        source="naukri",
        external_id="gl-4-7",
        title="AI Engineer",
        company="Glencore",
        location="Chennai, India",
        job_url="https://example.com/glencore",
        description="Exp: 4 - 7Chennai, India\nBuild LLM and RAG pipelines.",
        posted_at=now_ts - timedelta(hours=3),
    )
    raw_colon = RawJob(
        source="linkedin",
        external_id="mk-4-plus",
        title="AI Engineer",
        company="Maersk",
        location="Bengaluru, India",
        job_url="https://example.com/maersk",
        description="* Experience: 4+ years of hands-on AI software engineering experience.",
        posted_at=now_ts - timedelta(hours=3),
    )
    raw_multiword = RawJob(
        source="greenhouse",
        external_id="st-7-plus",
        title="Software Engineer",
        company="Stripe",
        location="Bengaluru, India",
        job_url="https://example.com/stripe",
        description="Founded 12 years ago. Requires 7+ years of industry software engineering experience.",
        posted_at=now_ts - timedelta(hours=3),
    )
    raw_ok_india = RawJob(
        source="linkedin",
        external_id="ok-ind",
        title="AI Engineer",
        company="Sarvam",
        location="Bengaluru, India",
        job_url="https://example.com/sarvam-ok",
        description="Founded 12 years ago. 1-3 years of Python & LLM experience required.",
        posted_at=now_ts - timedelta(hours=2),
    )

    glued_job = normalizer.normalize(raw_glued)
    colon_job = normalizer.normalize(raw_colon)
    multiword_job = normalizer.normalize(raw_multiword)
    ok_india_job = normalizer.normalize(raw_ok_india)

    assert glued_job.experience_min == 4.0 and glued_job.experience_max == 7.0
    assert colon_job.experience_min == 4.0
    assert multiword_job.experience_min == 7.0
    assert ok_india_job.experience_min == 1.0 and ok_india_job.experience_max == 3.0

    assert india_filter.evaluate(glued_job, reference_time=now_ts).rejected_by == "experience"
    assert india_filter.evaluate(colon_job, reference_time=now_ts).rejected_by == "experience"
    assert india_filter.evaluate(multiword_job, reference_time=now_ts).rejected_by == "experience"
    assert india_filter.evaluate(ok_india_job, reference_time=now_ts).passed is True

    # 2. Abroad filter accepts Global Remote & non-India international <=2.5y roles, excludes India & blank
    global_remote_job = normalizer.normalize(
        RawJob(
            source="himalayas",
            external_id="rem-1",
            title="AI Engineer",
            company="GlobalAI",
            location="Worldwide",
            work_mode="Remote",
            job_url="https://example.com/global-ai",
            description="2+ years building agentic workflows in Python.",
            posted_at=now_ts - timedelta(hours=5),
        )
    )
    abroad_onsite_job = normalizer.normalize(
        RawJob(
            source="greenhouse",
            external_id="uk-1",
            title="AI Engineer",
            company="LondonLabs",
            location="Remote, United Kingdom",
            work_mode="Remote",
            job_url="https://example.com/london-ai",
            description="1-2 years of experience in RAG and FastAPI.",
            posted_at=now_ts - timedelta(hours=5),
        )
    )
    sre_three_plus = normalizer.normalize(
        RawJob(
            source="greenhouse",
            external_id="sre-3p",
            title="AI Engineer",
            company="Elastic",
            location="United States",
            work_mode="Remote",
            job_url="https://example.com/elastic-sre",
            description="3+ years in SRE, platform engineering or infrastructure engineering.",
            posted_at=now_ts - timedelta(hours=5),
        )
    )
    abroad_onsite_non_remote = normalizer.normalize(
        RawJob(
            source="greenhouse",
            external_id="hybrid-uk",
            title="AI Engineer",
            company="HybridUK",
            location="London, UK",
            work_mode="Hybrid",
            job_url="https://example.com/hybrid-uk",
            description="1-2 years of AI experience.",
            posted_at=now_ts - timedelta(hours=5),
        )
    )
    blank_loc_job = normalizer.normalize(
        RawJob(
            source="greenhouse",
            external_id="blank-1",
            title="AI Engineer",
            company="NoLoc",
            location="",
            job_url="https://example.com/noloc",
            description="1-2 years of AI experience.",
            posted_at=now_ts - timedelta(hours=5),
        )
    )
    assert sre_three_plus.experience_min == 3.0
    assert abroad_filter.evaluate(sre_three_plus, reference_time=now_ts).rejected_by == "experience"
    assert abroad_filter.evaluate(abroad_onsite_non_remote, reference_time=now_ts).rejected_by == "location"
    assert abroad_filter.evaluate(global_remote_job, reference_time=now_ts).passed is True
    assert abroad_filter.evaluate(abroad_onsite_job, reference_time=now_ts).passed is True
    assert abroad_filter.evaluate(ok_india_job, reference_time=now_ts).rejected_by == "location"
    assert abroad_filter.evaluate(blank_loc_job, reference_time=now_ts).rejected_by == "location"

    # 3. API region tabs + runtime filtering of stale 3-5y / AI-ineligible rows
    config_dir = tmp_path / "config"
    config_dir.mkdir(parents=True)
    (config_dir / "preferences.json").write_text(
        json.dumps(prefs.model_dump(mode="json")), encoding="utf-8"
    )
    (config_dir / "companies.json").write_text("[]", encoding="utf-8")
    (config_dir / "sources.json").write_text("{}", encoding="utf-8")

    settings = Settings(
        base_dir=tmp_path,
        config_dir=config_dir,
        data_dir=tmp_path / "data",
        raw_data_dir=tmp_path / "data" / "raw",
        logs_dir=tmp_path / "logs",
        backups_dir=tmp_path / "backups",
        resumes_dir=tmp_path / "resumes",
        companies_file=config_dir / "companies.json",
        preferences_file=config_dir / "preferences.json",
        sources_file=config_dir / "sources.json",
        candidate_profile_file=tmp_path / "candidate_profile.json",
        jobs_file=tmp_path / "data" / "jobs.jsonl",
        relevant_jobs_file=tmp_path / "data" / "relevant_jobs.jsonl",
        undated_new_jobs_file=tmp_path / "data" / "undated_new_jobs.jsonl",
        abroad_jobs_file=tmp_path / "data" / "abroad_jobs.jsonl",
        evaluations_file=tmp_path / "data" / "evaluations.jsonl",
        applications_file=tmp_path / "data" / "applications.jsonl",
        notifications_file=tmp_path / "data" / "notifications.jsonl",
        pending_ai_file=tmp_path / "data" / "pending_ai.jsonl",
        seen_jobs_file=tmp_path / "data" / "seen_jobs.json",
        source_state_file=tmp_path / "data" / "source_state.json",
        failed_jobs_file=tmp_path / "data" / "failed_jobs.jsonl",
        search_metrics_file=tmp_path / "data" / "search_metrics.json",
        search_runs_file=tmp_path / "data" / "search_runs.jsonl",
        ai_requirements_file=tmp_path / "data" / "ai_engineer_requirements.json",
    )
    settings.ensure_directories()
    engine = JobHunterEngine(settings)

    stale_ineligible_ind = JobRecord(
        job_id="stale-3-5",
        external_id="stale-1",
        title="AI Engineer",
        company="OldCo",
        location="Bengaluru, India",
        source="linkedin",
        job_url="https://example.com/oldco",
        description="Requires 3-5 years of experience.",
        experience_min=3.0,
        experience_max=5.0,
        posted_at=now_ts - timedelta(hours=2),
        first_seen_at=now_ts,
        last_seen_at=now_ts,
    )
    ai_ineligible_ind = JobRecord(
        job_id="ai-inelig",
        external_id="ai-1",
        title="AI Engineer",
        company="SkipCo",
        location="Chennai, India",
        source="linkedin",
        job_url="https://example.com/skipco",
        description="2+ years experience required.",
        experience_min=2.0,
        posted_at=now_ts - timedelta(hours=2),
        first_seen_at=now_ts,
        last_seen_at=now_ts,
    )

    await engine.repository.append_jobs(
        [ok_india_job, stale_ineligible_ind, ai_ineligible_ind, abroad_onsite_job, global_remote_job]
    )
    await engine.repository.append_relevant_jobs(
        [
            RelevantJobRecord(job=ok_india_job, matched_reasons=["Role match"]),
            RelevantJobRecord(job=stale_ineligible_ind, matched_reasons=["Stale slip"]),
            RelevantJobRecord(job=ai_ineligible_ind, matched_reasons=["Pre-AI"]),
        ]
    )
    await engine.repository.append_abroad_jobs(
        [
            RelevantJobRecord(job=abroad_onsite_job, matched_reasons=["Abroad"]),
            RelevantJobRecord(job=global_remote_job, matched_reasons=["Global Remote"]),
        ]
    )
    await engine.repository.append_evaluations(
        [
            EvaluatedJobRecord(
                job_id=ai_ineligible_ind.job_id,
                title=ai_ineligible_ind.title,
                company=ai_ineligible_ind.company,
                source=ai_ineligible_ind.source,
                job_url=ai_ineligible_ind.job_url,
                evaluated_at=now_ts,
                evaluation=AIEvaluationResult(
                    eligible=False,
                    match_score=30,
                    priority="poor",
                    experience_match=False,
                    mandatory_requirements_met=False,
                    reason="Requires 4+ years experience",
                    recommendation="SKIP",
                ),
            )
        ]
    )

    client = TestClient(create_app(engine))
    india_resp = client.get("/api/jobs?region=india&relevant_only=true").json()
    assert [row["job_id"] for row in india_resp["items"]] == [ok_india_job.job_id]
    assert india_resp["region_counts"] == {"india": 1, "abroad": 2}

    abroad_resp = client.get("/api/jobs?region=abroad&relevant_only=true").json()
    assert [row["job_id"] for row in abroad_resp["items"]] == [
        global_remote_job.job_id,
        abroad_onsite_job.job_id,
    ]
    assert abroad_resp["items"][0]["abroad_scope"] == "Global Remote"
    assert abroad_resp["items"][1]["abroad_scope"] == "Country Remote"
    assert client.get("/api/system/overview?region=abroad").json()["relevant_jobs"] == 2

    # 4. Resume-based stack alignment & SKIP filtering across India + Abroad
    profile = CandidateProfile(
        headline="Software Engineer | GenAI Engineer",
        total_experience_years=2.5,
        skills=["Python", "FastAPI", "SQL", "GenAI", "LLM", "RAG"],
    )
    cand_skills = extract_candidate_skill_tokens(profile)
    resume_rf_abroad = RuleFilter(prefs, region="abroad", candidate_skills=cand_skills)

    go_abroad = normalizer.normalize(
        RawJob(
            source="greenhouse",
            external_id="go-1",
            title="Backend Engineer (Go)",
            company="GitLab",
            location="Remote, Global",
            work_mode="Remote",
            job_url="https://example.com/gitlab-go",
            description="2+ years building Go microservices.",
            posted_at=now_ts - timedelta(hours=4),
        )
    )
    java_ai = normalizer.normalize(
        RawJob(
            source="jobspy_naukri",
            external_id="java-ai",
            title="Java Developer + AI",
            company="Infosys",
            location="Bengaluru, India",
            job_url="https://example.com/java-ai",
            description="2+ years Java + AI.",
            posted_at=now_ts - timedelta(hours=2),
        )
    )
    sales_eng = normalizer.normalize(
        RawJob(
            source="hasjob",
            external_id="sales-1",
            title="Founding Global Sales Engineer",
            company="Irth Labs",
            location="Worldwide",
            work_mode="Remote",
            job_url="https://example.com/sales-eng",
            description="Commission-only technical sales role.",
            posted_at=now_ts - timedelta(hours=2),
        )
    )
    python_mixed = normalizer.normalize(
        RawJob(
            source="greenhouse",
            external_id="py-mix",
            title="Software Engineer - AI Native, Python, Golang",
            company="Cisco",
            location="Bengaluru, India",
            job_url="https://example.com/cisco-py",
            description="2+ years with Python backends.",
            posted_at=now_ts - timedelta(hours=2),
        )
    )
    assert resume_rf_abroad.evaluate(go_abroad, reference_time=now_ts).rejected_by == "resume_skill_mismatch"
    assert resume_rf_abroad.evaluate(sales_eng, reference_time=now_ts).rejected_by == "role_relevance"
    resume_rf_india = RuleFilter(prefs, region="india", candidate_skills=cand_skills)
    assert resume_rf_india.evaluate(java_ai, reference_time=now_ts).rejected_by == "resume_skill_mismatch"
    assert resume_rf_india.evaluate(python_mixed, reference_time=now_ts).passed is True

    # Saving CandidateProfile + AI SKIP row hides both mismatched stacks and SKIP-rated jobs via API.
    (tmp_path / "candidate_profile.json").write_text(
        json.dumps(profile.model_dump(mode="json")), encoding="utf-8"
    )
    await engine.repository.append_abroad_jobs(
        [RelevantJobRecord(job=go_abroad, matched_reasons=["Legacy pre-resume"])]
    )
    await engine.repository.append_evaluations(
        [
            EvaluatedJobRecord(
                job_id=abroad_onsite_job.job_id,
                title=abroad_onsite_job.title,
                company=abroad_onsite_job.company,
                source=abroad_onsite_job.source,
                job_url=abroad_onsite_job.job_url,
                evaluated_at=now_ts,
                evaluation=AIEvaluationResult(
                    eligible=True,
                    match_score=52,
                    priority="low",
                    experience_match=True,
                    mandatory_requirements_met=True,
                    reason="Weak skill alignment with candidate resume",
                    recommendation="SKIP",
                ),
            )
        ]
    )
    refreshed_abroad = client.get("/api/jobs?region=abroad&relevant_only=true").json()
    assert [row["job_id"] for row in refreshed_abroad["items"]] == [global_remote_job.job_id]

    # 5. JobMatcher passes abroad search_region and avoids leaking India city constraints
    from ai.job_matcher import JobMatcher

    captured_prompts: list[str] = []

    class _StubClient:
        is_configured = True

        async def complete_json(self, *, system_prompt, user_prompt, response_model, **_kw):
            captured_prompts.append(user_prompt)
            return AIEvaluationResult(
                eligible=True,
                match_score=82,
                priority="high",
                experience_match=True,
                matched_skills=["Python", "RAG"],
                missing_skills=[],
                mandatory_requirements_met=True,
                uncertainties=[],
                reason="Strong skill fit",
                recommendation="APPLY",
            )

    matcher = JobMatcher(nvidia_client=_StubClient())
    abroad_profile = profile.model_copy(
        update={"preferred_locations": ["Bengaluru", "Chennai", "Coimbatore"]}
    )
    eval_rec = await matcher.evaluate_job(
        job=global_remote_job,
        profile=abroad_profile,
        preferences=prefs,
        region="abroad",
    )
    assert eval_rec.evaluation.eligible is True
    assert '"search_region": "abroad"' in captured_prompts[0]
    assert "Bengaluru" not in captured_prompts[0]
    assert "Coimbatore" not in captured_prompts[0]

    # 6. today_only & progressive multi-day discovered_dates loading
    yesterday_ts = now_ts - timedelta(days=1)
    yesterday_ind = JobRecord(
        job_id="ind-yday",
        external_id="yday-1",
        title="AI Engineer",
        company="YesterdayCo",
        location="Bengaluru, India",
        source="linkedin",
        job_url="https://example.com/ydayco",
        description="2+ years Python AI.",
        experience_min=2.0,
        posted_at=yesterday_ts,
        first_seen_at=yesterday_ts,
        last_seen_at=yesterday_ts,
    )
    await engine.repository.append_jobs([yesterday_ind])
    await engine.repository.append_relevant_jobs(
        [RelevantJobRecord(job=yesterday_ind, matched_reasons=["Role match"])]
    )
    today_only_resp = client.get("/api/jobs?region=india&relevant_only=true&today_only=true").json()
    today_iso = today_only_resp["today_date"]
    yday_iso = yesterday_ts.astimezone(engine.tz).date().isoformat()
    assert [row["job_id"] for row in today_only_resp["items"]] == [ok_india_job.job_id]
    assert today_only_resp["available_dates"] == sorted([today_iso, yday_iso], reverse=True)
    assert today_only_resp["date_counts"][today_iso] == 1
    assert today_only_resp["date_counts"][yday_iso] == 1

    both_days_resp = client.get(
        f"/api/jobs?region=india&relevant_only=true&discovered_dates={today_iso},{yday_iso}"
    ).json()
    assert [row["job_id"] for row in both_days_resp["items"]] == [ok_india_job.job_id, yesterday_ind.job_id]


@pytest.mark.asyncio
async def test_tn_bengaluru_global_remote_etag_streaming_and_collectors(
    tmp_path: Path,
) -> None:
    """Verify TN+BLR (no Hyderabad), ETag 304, Dover/Teamtailor/WorkingNomads, worldwide JobSpy, fast scheduler & SSE events."""
    from collectors.aggregators import WorkingNomadsCollector
    from collectors.ats import DoverCollector, TeamtailorCollector
    from discovery.ats_detector import ATSDetector

    now_ts = datetime.now(timezone.utc)
    norm = JobNormalizer()

    # 1. All Tamil Nadu cities + Bengaluru pass; Hyderabad excluded
    tn_prefs = SearchPreferences(
        experience_min_years=0,
        experience_max_years=2.5,
        primary_locations=["Bengaluru", "Bangalore", "Chennai", "Coimbatore", "Madurai", "Trichy", "Hosur", "Salem"],
        additional_locations=["Tamil Nadu", "TN, India", "Remote India"],
        target_roles=["AI Engineer", "Software Engineer"],
        enforce_freshness=False,
    )
    rf_tn = RuleFilter(tn_prefs, region="india")
    madurai_job = norm.normalize(
        RawJob(
            source="linkedin",
            external_id="tn-madurai",
            title="AI Engineer",
            company="MaduraiTech",
            location="Madurai, Tamil Nadu, India",
            job_url="https://example.com/madurai",
            posted_at=now_ts,
        )
    )
    blr_job = norm.normalize(
        RawJob(
            source="ashby",
            external_id="ka-blr",
            title="AI Engineer",
            company="BLRLabs",
            location="Bengaluru, Karnataka, India",
            job_url="https://example.com/blr",
            posted_at=now_ts,
        )
    )
    hyd_job = norm.normalize(
        RawJob(
            source="linkedin",
            external_id="ts-hyd",
            title="AI Engineer",
            company="HydCorp",
            location="Hyderabad, Telangana, India",
            job_url="https://example.com/hyd",
            posted_at=now_ts,
        )
    )
    assert rf_tn.evaluate(madurai_job).passed is True
    assert rf_tn.evaluate(blr_job).passed is True
    assert rf_tn.evaluate(hyd_job).rejected_by == "location"

    # 2. HTTP 304 ETag short-circuit on GreenhouseCollector
    def etag_handler(req: httpx.Request) -> httpx.Response:
        if req.headers.get("If-None-Match") == '"v2"':
            return httpx.Response(304, headers={"ETag": '"v2"'})
        return httpx.Response(200, json={"jobs": []}, headers={"ETag": '"v2"'})

    gh_company = CompanyConfig(company="ETagCo", ats="greenhouse", board_token="etagco")
    async with httpx.AsyncClient(transport=httpx.MockTransport(etag_handler)) as client:
        first_out = await GreenhouseCollector().collect(gh_company, client)
        second_out = await GreenhouseCollector().collect(
            gh_company, client, etag=first_out.etag
        )
    assert first_out.ok and first_out.etag == '"v2"' and not first_out.not_modified
    assert second_out.ok and second_out.not_modified is True and second_out.jobs == []

    # 3. Dover, Teamtailor, WorkingNomads & ATSDetector
    detector = ATSDetector()
    dover_det = await detector.detect("https://app.dover.com/apply/demo-ai/123")
    tt_det = await detector.detect("https://demo-euro.teamtailor.com/jobs")
    assert dover_det and dover_det.ats == "dover" and dover_det.board_token == "demo-ai"
    assert tt_det and tt_det.ats == "teamtailor" and tt_det.board_token == "demo-euro"

    def multi_handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if "app.dover.com/api/v1/careers-page/demo-ai/jobs" in url:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "dv-1",
                            "title": "Applied AI Engineer",
                            "locations": [{"name": "Remote, Worldwide"}],
                            "is_remote": True,
                            "description": "Python FastAPI LLM RAG",
                        }
                    ]
                },
            )
        if "teamtailor.com/jobs.rss" in url:
            return httpx.Response(
                200,
                text="""<rss version="2.0" xmlns:tt="https://teamtailor.com/locations"><channel><item>
                <title>AI Engineer</title>
                <link>https://demo-euro.teamtailor.com/jobs/1</link>
                <guid>tt-1</guid>
                <tt:remotestatus>fully_remote</tt:remotestatus>
                <description>Build LLM systems in Python.</description>
                </item></channel></rss>""",
            )
        if "workingnomads.com/api/exposed_jobs" in url:
            return httpx.Response(
                200,
                json=[
                    {
                        "url": "https://www.workingnomads.com/jobs/ai-1",
                        "title": "GenAI Python Engineer",
                        "company_name": "NomadAI",
                        "location": "Anywhere",
                        "category_name": "Development",
                        "tags": "python,llm,fastapi",
                        "description": "1-3 years experience in Python & LLMs.",
                    }
                ],
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(multi_handler)) as client:
        dv_out = await DoverCollector().collect(
            CompanyConfig(company="DoverDemo", ats="dover", board_token="demo-ai"),
            client,
        )
        tt_out = await TeamtailorCollector().collect(
            CompanyConfig(company="TTDemo", ats="teamtailor", board_token="demo-euro"),
            client,
        )
        wn_out = await WorkingNomadsCollector().collect(client)

    assert dv_out.ok and len(dv_out.jobs) == 1 and dv_out.jobs[0].work_mode == "Remote"
    assert tt_out.ok and len(tt_out.jobs) == 1 and tt_out.jobs[0].work_mode == "Remote"
    assert wn_out.ok and len(wn_out.jobs) == 1 and wn_out.jobs[0].location == "Anywhere"

    # 4. Worldwide JobSpy search plan + country_indeed resolver
    js_col = JobSpyCollector()
    js_cfg = JobSpySourceSettings(
        boolean_query_groups=['("AI Engineer")'],
        boolean_supported_sites=["indeed"],
        locations=["Chennai, Tamil Nadu"],
        include_remote_india_search=True,
        remote_query_limit=1,
        include_global_remote_search=True,
        global_remote_locations=["United States", "Germany"],
        global_remote_query_limit=1,
    )
    plan = js_col._build_search_plan("indeed", js_cfg, None)
    assert ('("AI Engineer")', "United States", True) in plan
    assert ('("AI Engineer")', "Germany", True) in plan
    assert js_col._resolve_country_indeed("United States", "India") == "USA"
    assert js_col._resolve_country_indeed("United Kingdom", "India") == "UK"
    assert js_col._resolve_country_indeed("Madurai, Tamil Nadu", "India") == "India"

    # 5. Fast scheduler job + Global Remote priority promotion + SSE event hub
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "preferences.json").write_text(
        json.dumps(tn_prefs.model_dump(mode="json")), encoding="utf-8"
    )
    (config_dir / "companies.json").write_text(
        json.dumps(
            [
                {
                    "company": "GlobalRemoteCo",
                    "ats": "greenhouse",
                    "board_token": "grc",
                    "priority": "medium",
                    "enabled": True,
                }
            ]
        ),
        encoding="utf-8",
    )
    (config_dir / "sources.json").write_text("{}", encoding="utf-8")

    settings = Settings(
        base_dir=tmp_path,
        config_dir=config_dir,
        data_dir=tmp_path / "data",
        raw_data_dir=tmp_path / "data" / "raw",
        logs_dir=tmp_path / "logs",
        backups_dir=tmp_path / "backups",
        resumes_dir=tmp_path / "resumes",
        companies_file=config_dir / "companies.json",
        preferences_file=config_dir / "preferences.json",
        sources_file=config_dir / "sources.json",
        jobs_file=tmp_path / "data" / "jobs.jsonl",
        relevant_jobs_file=tmp_path / "data" / "relevant_jobs.jsonl",
        undated_new_jobs_file=tmp_path / "data" / "undated_new_jobs.jsonl",
        abroad_jobs_file=tmp_path / "data" / "abroad_jobs.jsonl",
        evaluations_file=tmp_path / "data" / "evaluations.jsonl",
        applications_file=tmp_path / "data" / "applications.jsonl",
        notifications_file=tmp_path / "data" / "notifications.jsonl",
        pending_ai_file=tmp_path / "data" / "pending_ai.jsonl",
        seen_jobs_file=tmp_path / "data" / "seen_jobs.json",
        source_state_file=tmp_path / "data" / "source_state.json",
        failed_jobs_file=tmp_path / "data" / "failed_jobs.jsonl",
        search_metrics_file=tmp_path / "data" / "search_metrics.json",
        search_runs_file=tmp_path / "data" / "search_runs.jsonl",
        ai_requirements_file=tmp_path / "data" / "ai_engineer_requirements.json",
    )
    settings.ensure_directories()
    engine = JobHunterEngine(settings)
    await engine.repository.append_jobs(
        [
            JobRecord(
                job_id="grc-1",
                external_id="1",
                title="AI Engineer",
                company="GlobalRemoteCo",
                location="Remote, Global",
                work_mode="Remote",
                source="greenhouse",
                job_url="https://boards.greenhouse.io/grc/jobs/1",
                first_seen_at=now_ts,
                last_seen_at=now_ts,
            )
        ]
    )
    reb = await engine.rebalance_company_priorities()
    assert reb["promoted"] == 1

    scheduler = JobHunterScheduler(engine)
    scheduler.start(run_immediately=False)
    try:
        sched_ids = {j["id"] for j in scheduler.get_jobs_summary()}
        assert "fast_remote_feeds" in sched_ids
    finally:
        scheduler.stop()

    q = engine.subscribe_events()
    engine.publish_event({"type": "new_job", "job_id": "grc-1"})
    delivered = await asyncio.wait_for(q.get(), timeout=1.0)
    assert delivered["job_id"] == "grc-1"
    engine.unsubscribe_events(q)


@pytest.mark.asyncio
async def test_telegram_dns_fallback_to_telegram_me_and_unstop_headers() -> None:
    seen_urls: list[str] = []
    unstop_headers: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        seen_urls.append(url)
        if "t.me/" in url:
            raise httpx.ConnectError("[Errno 11001] getaddrinfo failed", request=request)
        if "telegram.me/s/" in url:
            return httpx.Response(
                200,
                text="""
                <div class="tgme_widget_message" data-post="chan/1">
                  <div class="tgme_widget_message_text">
                    Role: AI Engineer<br/>
                    Company: MirrorCo<br/>
                    Location: Bengaluru<br/>
                    Apply: <a href="https://mirror.example/jobs/1">https://mirror.example/jobs/1</a>
                  </div>
                  <time datetime="2026-12-20T10:00:00+00:00"></time>
                </div>
                """,
            )
        if "unstop.com" in url:
            unstop_headers.update({k.lower(): v for k, v in request.headers.items()})
            return httpx.Response(200, json={"data": {"data": []}})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        tg = await TelegramChannelsCollector().collect(["chan1", "chan2"], client)
        uns = await UnstopCollector().collect(
            client, opportunities=("jobs",), search_terms=("python",), pages=1
        )

    assert len(tg) == 2
    assert tg[0].ok and tg[0].jobs[0].company == "MirrorCo"
    assert tg[1].ok and len(tg[1].jobs) == 1
    # Second channel goes straight to telegram.me once fallback succeeds
    assert seen_urls == [
        "https://t.me/s/chan1",
        "https://telegram.me/s/chan1",
        "https://telegram.me/s/chan2",
        "https://unstop.com/api/public/opportunity/search-result?opportunity=jobs&per_page=40&page=1&oppstatus=open&searchTerm=python",
    ]
    assert uns.ok
    assert "chrome/" in unstop_headers.get("user-agent", "").lower()
    assert unstop_headers.get("referer") == "https://unstop.com/jobs"



