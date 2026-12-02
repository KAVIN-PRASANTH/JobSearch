"""Unit tests for AsyncTaskQueue, AsyncWorkerPool, ClosedJobChecker, and Scheduler."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from config.settings import Settings
from core.engine import JobHunterEngine
from core.scheduler import JobHunterScheduler
from core.task_queue import AsyncTaskQueue
from core.worker_pool import AsyncWorkerPool
from models.job import JobRecord
from processing.closed_job_checker import ClosedJobChecker


@pytest.mark.asyncio
async def test_task_queue_and_worker_pool_deduplicate_inflight_keys() -> None:
    queue = AsyncTaskQueue()
    pool = AsyncWorkerPool(queue, num_workers=2)
    executed: list[str] = []

    async def task(label: str) -> None:
        await asyncio.sleep(0.02)
        executed.append(label)

    added_1 = await queue.put("job:a", lambda: task("a"), priority=1)
    added_dup = await queue.put("job:a", lambda: task("a"), priority=1)
    added_2 = await queue.put("job:b", lambda: task("b"), priority=0)

    assert added_1 is True
    assert added_dup is False
    assert added_2 is True

    pool.start()
    await asyncio.sleep(0.15)
    await pool.stop()

    assert set(executed) == {"a", "b"}
    assert len(executed) == 2


@pytest.mark.asyncio
async def test_closed_job_checker_marks_404_and_vanished_jobs_closed() -> None:
    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    j1 = JobRecord(
        job_id="j1",
        external_id="101",
        title="AI Engineer",
        company="Demo",
        source="greenhouse",
        job_url="https://boards.greenhouse.io/demo/jobs/101",
        first_seen_at=now,
        last_seen_at=now,
    )
    j2 = JobRecord(
        job_id="j2",
        external_id="102",
        title="Python Engineer",
        company="Demo",
        source="greenhouse",
        job_url="https://boards.greenhouse.io/demo/jobs/102",
        first_seen_at=now,
        last_seen_at=now,
    )

    checker = ClosedJobChecker()
    updated_sweep, closed_sweep = checker.mark_missing_from_active_boards(
        [j1, j2], active_external_keys={("greenhouse", "demo", "101")}
    )
    assert closed_sweep == 1
    assert updated_sweep[0].status == "active"
    assert updated_sweep[1].status == "closed"

    def handler(request: httpx.Request) -> httpx.Response:
        if "102" in str(request.url):
            return httpx.Response(404)
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        updated_http, closed_http = await checker.verify_urls([j1, j2], client)
    assert closed_http == 1
    assert updated_http[0].status == "active"
    assert updated_http[1].status == "closed"


@pytest.mark.asyncio
async def test_scheduler_registers_jobs_and_honors_pause_resume(tmp_path: Path) -> None:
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
    engine = JobHunterEngine(settings)
    scheduler = JobHunterScheduler(engine)
    scheduler.start(run_immediately=False)

    jobs_summary = scheduler.get_jobs_summary()
    ids = {j["id"] for j in jobs_summary}
    assert {
        "ats_high_priority",
        "ats_standard_priority",
        "portals_aggregators",
        "company_discovery",
        "closed_job_check",
        "local_backup",
        "whatsapp_daily_summary",
    }.issubset(ids)

    engine.pause()
    assert engine.paused is True
    engine.resume()
    assert engine.paused is False
    scheduler.stop()

