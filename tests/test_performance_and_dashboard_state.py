"""Regression tests for incremental storage stats, dedup caching, API responsiveness, and pause/resume state."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from api import create_app
from collectors.base import CollectionOutcome
from config.settings import Settings
from core.engine import JobHunterEngine
from models.evaluation import AIEvaluationResult, EvaluatedJobRecord
from models.job import JobRecord, RawJob, RelevantJobRecord
from processing.ai_requirements_tracker import AIRequirementsTracker
from storage.file_manager import FileManager
from storage.job_repository import JobRepository


def _make_settings(tmp_path: Path) -> Settings:
    config_dir = tmp_path / "config"
    config_dir.mkdir(exist_ok=True)
    if not (config_dir / "companies.json").exists():
        (config_dir / "companies.json").write_text("[]", encoding="utf-8")
    if not (config_dir / "preferences.json").exists():
        (config_dir / "preferences.json").write_text(
            json.dumps(
                {
                    "primary_locations": ["Bengaluru"],
                    "target_roles": ["AI Engineer"],
                    "excluded_title_keywords": ["Senior"],
                    "enforce_freshness": False,
                }
            ),
            encoding="utf-8",
        )
    if not (config_dir / "sources.json").exists():
        (config_dir / "sources.json").write_text(
            json.dumps(
                {
                    "ats": {"enabled": True},
                    "jobspy": {"enabled": False},
                    "aggregators": {"enabled": False},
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
        resume_pdf_file=tmp_path / "resumes" / "resume.pdf",
        candidate_profile_file=tmp_path / "resumes" / "candidate_profile.json",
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
        nvidia_api_key=None,
    )
    settings.ensure_directories()
    return settings


@pytest.mark.asyncio
async def test_repository_incremental_overview_stats_and_find_by_id(tmp_path: Path) -> None:
    fm = FileManager()
    repo = JobRepository(
        file_manager=fm,
        jobs_file=tmp_path / "jobs.jsonl",
        relevant_jobs_file=tmp_path / "relevant_jobs.jsonl",
        seen_jobs_file=tmp_path / "seen_jobs.json",
        failed_jobs_file=tmp_path / "failed_jobs.jsonl",
    )
    tz = ZoneInfo("Asia/Kolkata")
    d1 = datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc)
    d2 = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)

    j1 = JobRecord(
        job_id="job-1",
        external_id="1",
        title="AI Engineer",
        company="Alpha",
        location="Bengaluru",
        source="greenhouse",
        job_url="https://example.com/1",
        first_seen_at=d1,
        last_seen_at=d1,
    )
    j2 = JobRecord(
        job_id="job-2",
        external_id="2",
        title="Python Developer",
        company="Beta",
        location="Chennai",
        source="lever",
        job_url="https://example.com/2",
        first_seen_at=d2,
        last_seen_at=d2,
    )

    assert repo.get_jobs_overview_stats(tz) == (0, {})
    assert repo.find_job_by_id("job-1") is None

    await repo.append_jobs([j1])
    total, daily = repo.get_jobs_overview_stats(tz)
    assert total == 1
    assert daily == {"2026-12-28": 1}

    # Append second job without invalidating summary; incremental byte scan must catch it.
    await repo.append_jobs([j2])
    total2, daily2 = repo.get_jobs_overview_stats(tz)
    assert total2 == 2
    assert daily2 == {"2026-12-28": 1, "2026-12-29": 1}

    found = repo.find_job_by_id("job-2")
    assert found is not None and found.company == "Beta"

    # Rewrite resets summary cache cleanly.
    await repo.rewrite_jobs([j2])
    total3, daily3 = repo.get_jobs_overview_stats(tz)
    assert total3 == 1
    assert daily3 == {"2026-12-29": 1}
    assert repo.find_job_by_id("job-1") is None


@pytest.mark.asyncio
async def test_region_cache_invalidates_and_overview_reflects_pause_resume(
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path)
    engine = JobHunterEngine(settings)
    now = datetime.now(timezone.utc)

    job = JobRecord(
        job_id="ind-1",
        external_id="1",
        title="AI Engineer",
        company="CacheCo",
        location="Bengaluru, India",
        source="greenhouse",
        job_url="https://example.com/cacheco/1",
        description="Python FastAPI LLM.",
        posted_at=now,
        first_seen_at=now,
        last_seen_at=now,
    )
    await engine.repository.append_jobs([job])
    await engine.repository.append_relevant_jobs(
        [RelevantJobRecord(job=job, matched_reasons=["Role match"])]
    )

    with TestClient(create_app(engine)) as client:
        ov1 = client.get("/api/system/overview?region=india")
        assert ov1.status_code == 200
        assert ov1.json()["status"] == "running"
        assert ov1.json()["india_jobs"] == 1

        jobs1 = client.get("/api/jobs?region=india&relevant_only=true")
        assert jobs1.status_code == 200
        assert jobs1.json()["total"] == 1

        # Pause & Resume transitions reflect immediately
        p_resp = client.post("/api/system/pause")
        assert p_resp.status_code == 200 and p_resp.json()["status"] == "paused"
        assert client.get("/api/system/overview").json()["status"] == "paused"

        r_resp = client.post("/api/system/resume")
        assert r_resp.status_code == 200 and r_resp.json()["status"] == "running"
        assert client.get("/api/system/overview").json()["status"] == "running"

        # Appending an AI SKIP evaluation must invalidate region cache immediately
        await engine.repository.append_evaluations(
            [
                EvaluatedJobRecord(
                    job_id=job.job_id,
                    title=job.title,
                    company=job.company,
                    source=job.source,
                    job_url=job.job_url,
                    evaluated_at=now,
                    evaluation=AIEvaluationResult(
                        eligible=False,
                        match_score=20,
                        priority="poor",
                        experience_match=False,
                        mandatory_requirements_met=False,
                        reason="Mismatch",
                        recommendation="SKIP",
                    ),
                )
            ]
        )
        jobs2 = client.get("/api/jobs?region=india&relevant_only=true")
        assert jobs2.status_code == 200
        assert jobs2.json()["total"] == 0
        assert client.get("/api/system/overview?region=india").json()["india_jobs"] == 0


@pytest.mark.asyncio
async def test_engine_stream_dedup_cache_and_tracker_skip_noop_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _make_settings(tmp_path)
    (settings.config_dir / "companies.json").write_text(
        json.dumps(
            [{"company": "Demo", "ats": "greenhouse", "board_token": "demo", "enabled": True}]
        ),
        encoding="utf-8",
    )
    now = datetime.now(timezone.utc)
    pre_job = JobRecord(
        job_id="pre-1",
        external_id="pre-ext",
        title="AI Engineer",
        company="Demo",
        location="Bengaluru, India",
        source="greenhouse",
        job_url="https://boards.greenhouse.io/demo/jobs/pre",
        first_seen_at=now,
        last_seen_at=now,
    )
    # Seed jobs.jsonl WITHOUT seen_jobs.json; _acquire_deduplicator must stream-index pre_job.
    engine = JobHunterEngine(settings)
    await engine.repository.append_jobs([pre_job])

    class StubGH:
        async def collect(self, company, client, rate_limiter=None, **_kw):
            return CollectionOutcome(
                source_key="greenhouse:demo",
                source_name="greenhouse",
                target_name=company.company,
                jobs=[
                    RawJob(
                        external_id="pre-ext",
                        title="AI Engineer",
                        company=company.company,
                        location="Bengaluru, India",
                        description="Python FastAPI",
                        source="greenhouse",
                        job_url="https://boards.greenhouse.io/demo/jobs/pre",
                    ),
                    RawJob(
                        external_id="new-ext",
                        title="Applied AI Engineer",
                        company=company.company,
                        location="Bengaluru, India",
                        description="Python LangGraph",
                        source="greenhouse",
                        job_url="https://boards.greenhouse.io/demo/jobs/new",
                    ),
                ],
            )

    monkeypatch.setattr(
        "core.engine.build_ats_collectors", lambda _s: {"greenhouse": StubGH()}
    )

    stats1 = await engine.run_cycle(ats_only=True, run_ai=False, send_notifications=False)
    assert stats1["duplicates_skipped"] == 1
    assert stats1["new_unique"] == 1
    assert engine._dedup_cache is not None

    # Second cycle reuses cached deduplicator & catches both as duplicates
    stats2 = await engine.run_cycle(ats_only=True, run_ai=False, send_notifications=False)
    assert stats2["duplicates_skipped"] == 2
    assert stats2["new_unique"] == 0

    # AIRequirementsTracker avoids redundant disk rewrites when nothing AI-related changed
    fm = FileManager()
    tracker = AIRequirementsTracker(fm, tmp_path / "ai_reqs.json")
    await tracker.update(jobs=[], tz_name="Asia/Kolkata")
    mtime_first = (tmp_path / "ai_reqs.json").stat().st_mtime_ns
    await tracker.update(jobs=[], tz_name="Asia/Kolkata")
    mtime_second = (tmp_path / "ai_reqs.json").stat().st_mtime_ns
    assert mtime_first == mtime_second
