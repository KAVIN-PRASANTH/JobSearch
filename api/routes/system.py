"""System overview, scheduler controls, discovery, resume parsing, and backups."""

from __future__ import annotations

import asyncio
import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from api.routes.jobs import _format_portal_name, _load_region_relevant_records
from core.engine import JobHunterEngine, load_companies


router = APIRouter()


@router.get("/overview")
async def get_overview(request: Request, region: str = "india") -> dict[str, Any]:
    engine: JobHunterEngine = request.app.state.engine
    scheduler = request.app.state.scheduler

    def _build_overview() -> dict[str, Any]:
        total_jobs, daily_total_map = engine.repository.get_jobs_overview_stats(
            engine.tz
        )
        evaluations = engine.repository.load_evaluations()
        applications = engine.repository.load_applications()
        companies = [
            c for c in load_companies(engine.settings.companies_file) if c.enabled
        ]
        metrics_summary = engine.metrics_manager.get_summary()
        region_records, dated_india_cnt, undated_india_cnt, abroad_cnt = (
            _load_region_relevant_records(
                engine,
                region=region,
                include_undated=True,
            )
        )

        now_local = datetime.now(engine.tz)
        today_date = now_local.date()
        jobs_today = daily_total_map.get(today_date.isoformat(), 0)
        applied_count = sum(1 for a in applications.values() if a.status == "applied")

        # Weekly bar breakdown (last 7 days) + per-day dashboard summary scoped to active region tab.
        weekly_counts: list[dict[str, Any]] = []
        daily_total: Counter[str] = Counter(daily_total_map)
        daily_relevant: Counter[str] = Counter()
        daily_portals: dict[str, Counter[str]] = defaultdict(Counter)

        for rel_rec, _, _ in region_records:
            j = rel_rec.job
            d_str = j.first_seen_at.astimezone(engine.tz).date().isoformat()
            daily_relevant[d_str] += 1
            portal = _format_portal_name(j.source)
            daily_portals[d_str][portal] += 1

        for offset in range(6, -1, -1):
            target_day = today_date - timedelta(days=offset)
            day_str = target_day.isoformat()
            weekly_counts.append(
                {
                    "day": target_day.strftime("%a"),
                    "date": day_str,
                    "count": daily_total.get(day_str, 0),
                }
            )

        all_day_keys = sorted(
            set(daily_total.keys()) | set(daily_relevant.keys()), reverse=True
        )[:14]
        daily_summary = [
            {
                "date": day_str,
                "day": datetime.fromisoformat(day_str).strftime("%a"),
                "total_discovered": daily_total.get(day_str, 0),
                "relevant_count": daily_relevant.get(day_str, 0),
                "portals": [
                    {"portal": p_name, "count": cnt}
                    for p_name, cnt in daily_portals.get(day_str, Counter()).most_common(6)
                ],
            }
            for day_str in all_day_keys
        ]

        is_abroad = region.strip().lower() == "abroad"
        return {
            "status": "paused" if engine.paused else "running",
            "region": "abroad" if is_abroad else "india",
            "companies_monitored": len(companies),
            "total_jobs": total_jobs,
            "jobs_discovered_today": jobs_today,
            "relevant_jobs": abroad_cnt if is_abroad else dated_india_cnt,
            "undated_new_jobs": 0 if is_abroad else undated_india_cnt,
            "india_jobs": dated_india_cnt + undated_india_cnt,
            "abroad_jobs": abroad_cnt,
            "evaluated_jobs": len(evaluations),
            "applications_submitted": applied_count,
            "weekly_counts": weekly_counts,
            "daily_summary": daily_summary,
            "total_runs": metrics_summary.get("total_runs", 0),
            "search_metrics": metrics_summary.get("last_run"),
            "integrations": {
                "nvidia_configured": engine.nvidia_client.is_configured,
                "whatsapp_configured": engine.whatsapp_client.is_configured,
                "whatsapp_provider": engine.settings.whatsapp_provider,
                "email_alerts_configured": bool(
                    engine.settings.imap_user and engine.settings.imap_password
                ),
                "resume_pdf_present": engine.resolve_resume_pdf() is not None,
                "candidate_profile_present": engine.settings.candidate_profile_file.exists(),
            },
            "scheduler_jobs": scheduler.get_jobs_summary() if scheduler else [],
        }

    return await asyncio.to_thread(_build_overview)


@router.post("/pause")
async def pause_scheduler(request: Request) -> dict[str, Any]:
    engine: JobHunterEngine = request.app.state.engine
    engine.pause()
    return {"status": "paused"}


@router.post("/resume")
async def resume_scheduler(request: Request) -> dict[str, Any]:
    engine: JobHunterEngine = request.app.state.engine
    engine.resume()
    return {"status": "running"}


@router.post("/run-now")
async def trigger_cycle(
    request: Request,
    ats_only: bool = False,
) -> dict[str, Any]:
    engine: JobHunterEngine = request.app.state.engine
    stats = await engine.run_cycle(ats_only=ats_only)
    return {
        "targets_succeeded": stats["targets_succeeded"],
        "targets_failed": stats["targets_failed"],
        "raw_collected": stats["raw_collected"],
        "new_unique": stats["new_unique"],
        "relevant_count": stats["relevant_count"],
        "ai_evaluated_count": stats["ai_evaluated_count"],
        "whatsapp_sent": stats["whatsapp_sent"],
    }


@router.post("/discover")
async def trigger_discovery(request: Request) -> dict[str, Any]:
    engine: JobHunterEngine = request.app.state.engine
    discovered = await engine.run_discovery()
    return {
        "discovered_count": len(discovered),
        "companies": [c.model_dump(mode="json") for c in discovered],
    }


@router.post("/parse-resume")
async def trigger_resume_parse(
    request: Request, force: bool = True
) -> dict[str, Any]:
    engine: JobHunterEngine = request.app.state.engine
    resume_pdf = engine.resolve_resume_pdf()
    if resume_pdf is None:
        raise HTTPException(
            status_code=400,
            detail=f"Place your resume PDF in {engine.settings.resumes_dir}",
        )
    if not engine.nvidia_client.is_configured:
        raise HTTPException(
            status_code=400,
            detail="NVIDIA_API_KEY is not configured in .env",
        )
    profile = await engine.resume_parser.parse_and_save(
        pdf_path=resume_pdf,
        output_path=engine.settings.candidate_profile_file,
        force=force,
    )
    return profile.model_dump(mode="json")


@router.post("/backup")
async def trigger_backup(request: Request) -> dict[str, str]:
    engine: JobHunterEngine = request.app.state.engine
    path = await asyncio.to_thread(engine.create_backup)
    return {"backup_path": str(path)}


@router.get("/metrics")
async def get_search_metrics(request: Request) -> dict[str, Any]:
    """Return cumulative and latest JSON search performance metrics."""
    engine: JobHunterEngine = request.app.state.engine
    return engine.metrics_manager.get_summary()


@router.get("/ai-requirements")
async def get_ai_requirements_report(request: Request) -> dict[str, Any]:
    """Return collected requirements and resume skill gaps across AI Engineer roles."""
    engine: JobHunterEngine = request.app.state.engine
    return await asyncio.to_thread(engine.ai_requirements_tracker.get_report)


@router.get("/events")
async def stream_system_events(request: Request) -> StreamingResponse:
    """Server-Sent Events endpoint pushing newly matched jobs immediately."""
    engine: JobHunterEngine = request.app.state.engine
    queue = engine.subscribe_events()

    async def _event_generator():
        try:
            yield "retry: 3000\n\n"
            yield f"data: {json.dumps({'type': 'connected'})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=20.0)
                    yield f"data: {json.dumps(payload, default=str)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            engine.unsubscribe_events(queue)

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )

