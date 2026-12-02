"""Unit tests for local storage persistence and end-to-end dry-run pipeline."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from config.settings import Settings
from main import run_pipeline
from models.job import JobRecord
from storage.file_manager import FileManager
from storage.job_repository import JobRepository
from storage.state_manager import StateManager


@pytest.mark.asyncio
async def test_file_manager_atomic_json_and_resilient_jsonl(tmp_path: Path) -> None:
    fm = FileManager()
    json_path = tmp_path / "state.json"
    await fm.write_json_atomic(json_path, {"ok": True, "count": 3})
    assert fm.read_json(json_path) == {"ok": True, "count": 3}

    jsonl_path = tmp_path / "jobs.jsonl"
    await fm.append_jsonl(jsonl_path, [{"job_id": "a"}, {"job_id": "b"}])
    # Simulate trailing partial line corruption.
    with open(jsonl_path, "a", encoding="utf-8") as handle:
        handle.write('{"job_id": "corrupted"\n')

    records = fm.read_jsonl(jsonl_path)
    assert records == [{"job_id": "a"}, {"job_id": "b"}]


@pytest.mark.asyncio
async def test_state_manager_tracks_success_and_failures(tmp_path: Path) -> None:
    fm = FileManager()
    sm = StateManager(fm, tmp_path / "source_state.json")
    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)

    sm.record_failure("greenhouse:demo", timestamp=now, error="timeout")
    assert sm.get_all()["greenhouse:demo"]["status"] == "degraded"

    sm.record_success("greenhouse:demo", timestamp=now, jobs_fetched=14)
    assert sm.get_all()["greenhouse:demo"]["status"] == "active"
    assert sm.get_all()["greenhouse:demo"]["jobs_fetched"] == 14
    await sm.save()

    reloaded = StateManager(fm, tmp_path / "source_state.json")
    assert reloaded.get_all()["greenhouse:demo"]["jobs_fetched"] == 14


@pytest.mark.asyncio
async def test_job_repository_roundtrip(tmp_path: Path) -> None:
    fm = FileManager()
    repo = JobRepository(
        file_manager=fm,
        jobs_file=tmp_path / "jobs.jsonl",
        relevant_jobs_file=tmp_path / "relevant_jobs.jsonl",
        seen_jobs_file=tmp_path / "seen_jobs.json",
        failed_jobs_file=tmp_path / "failed_jobs.jsonl",
    )
    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    job = JobRecord(
        job_id="abc123",
        external_id="99",
        title="AI Engineer",
        company="Demo",
        location="Bengaluru, India",
        source="greenhouse",
        job_url="https://boards.greenhouse.io/demo/jobs/99",
        first_seen_at=now,
        last_seen_at=now,
    )
    written = await repo.append_jobs([job])
    assert written == 1
    loaded = repo.load_jobs()
    assert len(loaded) == 1
    assert loaded[0].job_id == "abc123"


@pytest.mark.asyncio
async def test_pipeline_runs_with_local_temp_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    companies_path = tmp_path / "companies.json"
    companies_path.write_text(
        json.dumps(
            [
                {
                    "company": "Demo AI",
                    "ats": "greenhouse",
                    "board_token": "demo",
                    "enabled": True,
                }
            ]
        ),
        encoding="utf-8",
    )
    prefs_path = tmp_path / "preferences.json"
    prefs_path.write_text(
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
    sources_path = tmp_path / "sources.json"
    sources_path.write_text(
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
        config_dir=tmp_path,
        data_dir=tmp_path / "data",
        raw_data_dir=tmp_path / "data" / "raw",
        logs_dir=tmp_path / "logs",
        backups_dir=tmp_path / "backups",
        resumes_dir=tmp_path / "resumes",
        companies_file=companies_path,
        preferences_file=prefs_path,
        sources_file=sources_path,
        resume_pdf_file=tmp_path / "resumes" / "resume.pdf",
        candidate_profile_file=tmp_path / "resumes" / "candidate_profile.json",
        jobs_file=tmp_path / "data" / "jobs.jsonl",
        relevant_jobs_file=tmp_path / "data" / "relevant_jobs.jsonl",
        evaluations_file=tmp_path / "data" / "evaluations.jsonl",
        applications_file=tmp_path / "data" / "applications.jsonl",
        notifications_file=tmp_path / "data" / "notifications.jsonl",
        pending_ai_file=tmp_path / "data" / "pending_ai.jsonl",
        seen_jobs_file=tmp_path / "data" / "seen_jobs.json",
        source_state_file=tmp_path / "data" / "source_state.json",
        failed_jobs_file=tmp_path / "data" / "failed_jobs.jsonl",
        nvidia_api_key=None,
    )
    settings.ensure_directories()

    from collectors.base import CollectionOutcome
    from models.job import RawJob

    class StubGreenhouse:
        async def collect(self, company, client, rate_limiter=None):
            return CollectionOutcome(
                source_key="greenhouse:demo",
                source_name="greenhouse",
                target_name=company.company,
                jobs=[
                    RawJob(
                        external_id="1",
                        title="AI Engineer",
                        company=company.company,
                        location="Bengaluru, India",
                        description="Python and FastAPI LLM development.",
                        source="greenhouse",
                        job_url="https://boards.greenhouse.io/demo/jobs/1",
                    ),
                    RawJob(
                        external_id="1",
                        title="AI Engineer",
                        company=company.company,
                        location="Bengaluru, India",
                        description="Python and FastAPI LLM development.",
                        source="greenhouse",
                        job_url="https://boards.greenhouse.io/demo/jobs/1",
                    ),
                ],
            )

    monkeypatch.setattr(
        "core.engine.build_ats_collectors",
        lambda _sources: {"greenhouse": StubGreenhouse()},
    )

    stats = await run_pipeline(settings=settings, ats_only=True)
    assert stats["raw_collected"] == 2
    assert stats["new_unique"] == 1
    assert stats["duplicates_skipped"] == 1
    assert stats["relevant_count"] == 1
    assert (tmp_path / "data" / "jobs.jsonl").exists()
    assert (tmp_path / "data" / "relevant_jobs.jsonl").exists()

