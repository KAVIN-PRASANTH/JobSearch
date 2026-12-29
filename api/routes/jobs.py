"""Job browsing, status updates, and AI application preparation endpoints."""

from __future__ import annotations

import asyncio
import threading
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from applications import (
    AnswerGenerator,
    ApplicationTracker,
    CoverLetterGenerator,
    ResumeSelector,
)
from core.engine import JobHunterEngine, load_preferences
from models.evaluation import ApplicationDraft, ApplicationStatus, EvaluatedJobRecord
from models.job import RelevantJobRecord
from models.preferences import SearchPreferences
from processing.rule_filter import RuleFilter, extract_candidate_skill_tokens


router = APIRouter()

_PRIORITY_RANK: dict[str, int] = {
    "excellent": 5,
    "high": 4,
    "medium": 3,
    "low": 2,
    "poor": 1,
}


def _format_portal_name(source: str) -> str:
    """Return user-friendly portal/ATS label for display."""
    low = source.strip().lower()
    mapping = {
        "jobspy_indeed": "Indeed",
        "jobspy_linkedin": "LinkedIn",
        "jobspy_glassdoor": "Glassdoor",
        "jobspy_naukri": "Naukri",
        "remoteok": "RemoteOK",
        "weworkremotely": "WeWorkRemotely",
        "himalayas": "Himalayas",
        "unstop": "Unstop",
        "telegram": "Telegram",
        "hackerearth": "HackerEarth",
        "hackerrank": "HackerRank",
        "jobicy": "Jobicy",
        "remotive": "Remotive",
        "hasjob": "HasJob",
        "hn_hiring": "HN Hiring",
        "python_org": "Python.org",
        "smartrecruiters": "SmartRecruiters",
        "zohorecruit": "Zoho Recruit",
        "pyjamahr": "PyjamaHR",
        "custom_html": "Career Page",
        "custom_browser": "Career Page",
    }
    return mapping.get(low, source.replace("_", " ").title())


def _extract_discovered_site(job_url: str | None, fallback_source: str) -> str:
    """Return clean website hostname from the discovered job URL."""
    if job_url:
        host = urlparse(job_url.strip()).netloc.lower()
        if host.startswith("www."):
            host = host[4:]
        if host:
            return host
    return fallback_source


class StatusUpdatePayload(BaseModel):
    status: ApplicationStatus
    notes: str | None = None


class PrepareApplicationPayload(BaseModel):
    questions: list[str] = Field(default_factory=list)


def _load_region_relevant_records(
    engine: JobHunterEngine,
    *,
    region: str = "india",
    include_undated: bool = True,
    eval_map: dict[str, EvaluatedJobRecord] | None = None,
    preferences: SearchPreferences | None = None,
) -> tuple[list[tuple[RelevantJobRecord, str, str | None]], int, int, int]:
    """Return strictly eligible, resume-aligned records for india/abroad tabs."""
    use_cache = eval_map is None and preferences is None
    cache_sig: tuple[Any, ...] | None = None
    cache_lock: threading.Lock | None = None
    if use_cache:
        cache_lock = getattr(engine, "_region_cache_lock", None)
        if cache_lock is None:
            cache_lock = threading.Lock()
            setattr(engine, "_region_cache_lock", cache_lock)
        cache_sig = (
            bool(include_undated),
            engine.repository._file_sig(engine.repository.relevant_jobs_file),
            engine.repository._file_sig(engine.repository.undated_new_jobs_file),
            engine.repository._file_sig(engine.repository.abroad_jobs_file),
            engine.repository._file_sig(engine.repository.evaluations_file),
            engine.repository._file_sig(engine.settings.preferences_file),
            engine.repository._file_sig(engine.settings.candidate_profile_file),
        )
        with cache_lock:
            cached_map: dict[bool, tuple[tuple[Any, ...], Any]] = getattr(
                engine, "_region_cache", {}
            )
            cached_entry = cached_map.get(bool(include_undated))
            if cached_entry is not None and cached_entry[0] == cache_sig:
                india_items, dated_india_count, undated_india_count, abroad_items = (
                    cached_entry[1]
                )
                reg = region.strip().lower()
                if reg == "abroad":
                    selected = list(abroad_items)
                elif reg == "all":
                    selected = [*india_items, *abroad_items]
                else:
                    selected = list(india_items)
                return (
                    selected,
                    dated_india_count,
                    undated_india_count,
                    len(abroad_items),
                )

    def _compute() -> tuple[
        list[tuple[RelevantJobRecord, str, str | None]],
        int,
        int,
        list[tuple[RelevantJobRecord, str, str | None]],
    ]:
        prefs = preferences or load_preferences(engine.settings.preferences_file)
        evals = eval_map if eval_map is not None else engine.repository.load_evaluations()
        cand_skills = extract_candidate_skill_tokens(engine.load_candidate_profile())
        rf_india = RuleFilter(
            prefs, enforce_freshness=False, region="india", candidate_skills=cand_skills
        )
        rf_abroad = RuleFilter(
            prefs, enforce_freshness=False, region="abroad", candidate_skills=cand_skills
        )

        def _passes_strict(
            rec: RelevantJobRecord, rf: RuleFilter
        ) -> tuple[bool, list[str]]:
            job = rec.job
            reasons: list[str] = []
            if prefs.target_roles and prefs.primary_locations:
                dec = rf.evaluate(job)
                if not dec.passed:
                    return False, reasons
                reasons = dec.reasons
            else:
                exp_ok, _, _ = rf._matches_experience(job)
                if not exp_ok:
                    return False, reasons
                for pat in rf._excluded_patterns:
                    if pat.search(job.title):
                        return False, reasons
                if job.employment_type and prefs.employment_types:
                    allowed_types = {t.lower() for t in prefs.employment_types}
                    if job.employment_type.lower() not in allowed_types:
                        return False, reasons
                if prefs.target_roles and not rf._matches_target_role(job.title):
                    return False, reasons
                stack_ok, _ = rf._matches_resume_stack(job)
                if not stack_ok:
                    return False, reasons
                if rf.region == "abroad":
                    if rf._is_india_location(job) is not None:
                        return False, reasons
                    loc_ok, loc_reason = rf._matches_location(job)
                    if not loc_ok:
                        return False, reasons
                    reasons = [loc_reason]

            ev = evals.get(job.job_id)
            if ev is not None and (
                not ev.evaluation.eligible
                or not ev.evaluation.experience_match
                or not ev.evaluation.mandatory_requirements_met
                or ev.evaluation.recommendation == "SKIP"
            ):
                return False, reasons
            return True, reasons

        india_items: list[tuple[RelevantJobRecord, str, str | None]] = []
        seen_india: set[str] = set()
        dated_india_count = 0
        undated_india_count = 0

        for rec in reversed(engine.repository.load_relevant_jobs()):
            if rec.job.job_id in seen_india:
                continue
            ok, _ = _passes_strict(rec, rf_india)
            if ok:
                seen_india.add(rec.job.job_id)
                dated_india_count += 1
                india_items.append((rec, "india", None))

        if include_undated:
            for rec in reversed(engine.repository.load_undated_new_jobs()):
                if rec.job.job_id in seen_india:
                    continue
                ok, _ = _passes_strict(rec, rf_india)
                if ok:
                    seen_india.add(rec.job.job_id)
                    undated_india_count += 1
                    india_items.append((rec, "india", None))

        abroad_items: list[tuple[RelevantJobRecord, str, str | None]] = []
        seen_abroad: set[str] = set()
        for rec in reversed(engine.repository.load_abroad_jobs()):
            if rec.job.job_id in seen_abroad or rec.job.job_id in seen_india:
                continue
            ok, dec_reasons = _passes_strict(rec, rf_abroad)
            if not ok:
                continue
            seen_abroad.add(rec.job.job_id)
            scope = (
                "Global Remote"
                if any("global remote" in r.lower() for r in dec_reasons)
                else "Country Remote"
            )
            abroad_items.append((rec, "abroad", scope))

        return india_items, dated_india_count, undated_india_count, abroad_items

    if use_cache and cache_lock is not None and cache_sig is not None:
        with cache_lock:
            cached_map = getattr(engine, "_region_cache", None)
            if cached_map is None:
                cached_map = {}
                setattr(engine, "_region_cache", cached_map)
            cached_entry = cached_map.get(bool(include_undated))
            if cached_entry is not None and cached_entry[0] == cache_sig:
                india_items, dated_india_count, undated_india_count, abroad_items = (
                    cached_entry[1]
                )
            else:
                result_tuple = _compute()
                cached_map[bool(include_undated)] = (cache_sig, result_tuple)
                india_items, dated_india_count, undated_india_count, abroad_items = (
                    result_tuple
                )
    else:
        india_items, dated_india_count, undated_india_count, abroad_items = _compute()

    reg = region.strip().lower()
    if reg == "abroad":
        selected = list(abroad_items)
    elif reg == "all":
        selected = [*india_items, *abroad_items]
    else:
        selected = list(india_items)
    return selected, dated_india_count, undated_india_count, len(abroad_items)


@router.get("")
async def list_jobs(
    request: Request,
    relevant_only: bool = True,
    include_undated: bool = True,
    region: str = "india",
    search: str | None = None,
    source: str | None = None,
    status: str | None = None,
    discovered_date: str | None = None,
    discovered_dates: str | None = None,
    today_only: bool = False,
    visited: str | None = None,
    sort: str = "priority",
    min_score: int = 0,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    engine: JobHunterEngine = request.app.state.engine

    def _query_sync() -> dict[str, Any]:
        eval_map = engine.repository.load_evaluations()
        app_map = engine.repository.load_applications()
        undated_ids = {r.job.job_id for r in engine.repository.load_undated_new_jobs()}
        relevant_ids = {r.job.job_id for r in engine.repository.load_relevant_jobs()}

        if relevant_only:
            candidate_entries, india_cnt, undated_cnt, abroad_cnt = (
                _load_region_relevant_records(
                    engine,
                    region=region,
                    include_undated=include_undated,
                )
            )
        else:
            _, india_cnt, undated_cnt, abroad_cnt = _load_region_relevant_records(
                engine,
                region=region,
                include_undated=include_undated,
            )
            prefs = load_preferences(engine.settings.preferences_file)
            rf_india = RuleFilter(prefs, enforce_freshness=False, region="india")
            rf_abroad = RuleFilter(prefs, enforce_freshness=False, region="abroad")
            reg = region.strip().lower()
            candidate_entries = []
            for job in reversed(engine.repository.load_jobs()):
                is_india = rf_india._is_india_location(job) is not None or (
                    (job.location or "").strip().lower() == "india"
                )
                if reg == "abroad":
                    if is_india or not rf_abroad._matches_location(job)[0]:
                        continue
                    scope = (
                        "Global Remote"
                        if "Global Remote" in rf_abroad._matches_location(job)[1]
                        else "Country Remote"
                    )
                    candidate_entries.append((RelevantJobRecord(job=job), "abroad", scope))
                else:
                    if reg == "india" and not is_india:
                        continue
                    candidate_entries.append((RelevantJobRecord(job=job), "india", None))

        latest_first_seen = max(
            (rec.job.first_seen_at.astimezone(engine.tz) for rec, _, _ in candidate_entries),
            default=None,
        )
        today_date = datetime.now(engine.tz).date().isoformat()

        items: list[dict[str, Any]] = []
        available_dates_set: set[str] = set()
        date_counts: dict[str, int] = {}
        available_sources_set: set[str] = set()
        search_q = (search or "").strip().lower()
        date_filter = (discovered_date or "").strip()
        visited_filter = (visited or "").strip().lower()

        selected_dates: set[str] | None = None
        if date_filter:
            selected_dates = {date_filter}
        elif discovered_dates:
            parsed_set = {d.strip() for d in discovered_dates.split(",") if d.strip()}
            if parsed_set:
                selected_dates = parsed_set
        elif today_only:
            selected_dates = {today_date}

        for rel_rec, item_region, abroad_scope in candidate_entries:
            job = rel_rec.job
            available_sources_set.add(job.source)
            if source and job.source != source:
                continue

            disc_site = _extract_discovered_site(job.job_url, job.source)
            portal_label = _format_portal_name(job.source)
            if search_q and (
                search_q not in job.title.lower()
                and search_q not in job.company.lower()
                and search_q not in (job.location or "").lower()
                and search_q not in disc_site
                and search_q not in portal_label.lower()
            ):
                continue

            ev = eval_map.get(job.job_id)
            score = ev.evaluation.match_score if ev else None
            if min_score > 0 and (score is None or score < min_score):
                continue

            app_rec = app_map.get(job.job_id)
            app_status = app_rec.status if app_rec else "new"
            if status and app_status != status:
                continue

            visited_at_dt = app_rec.visited_at if app_rec else None
            is_visited = visited_at_dt is not None or app_status == "applied"
            if visited_filter == "visited" and not is_visited:
                continue
            if visited_filter == "unvisited" and is_visited:
                continue

            first_seen_local = job.first_seen_at.astimezone(engine.tz)
            disc_date = first_seen_local.date().isoformat()
            disc_time = first_seen_local.strftime("%I:%M %p").lstrip("0")
            available_dates_set.add(disc_date)
            date_counts[disc_date] = date_counts.get(disc_date, 0) + 1
            if selected_dates is not None and disc_date not in selected_dates:
                continue

            is_recent_batch = (
                latest_first_seen is not None
                and not is_visited
                and disc_date == today_date
                and (latest_first_seen - first_seen_local).total_seconds() <= 900
            )

            is_undated_new = job.job_id in undated_ids and job.job_id not in relevant_ids
            items.append(
                {
                    "job_id": job.job_id,
                    "title": job.title,
                    "company": job.company,
                    "location": job.location,
                    "work_mode": job.work_mode,
                    "employment_type": job.employment_type,
                    "experience_min": job.experience_min,
                    "experience_max": job.experience_max,
                    "skills": job.skills,
                    "source": job.source,
                    "portal_name": portal_label,
                    "discovered_site": disc_site,
                    "discovered_date": disc_date,
                    "discovered_time": disc_time,
                    "is_recent": is_recent_batch,
                    "date_confidence": job.date_confidence,
                    "is_undated_new": is_undated_new,
                    "region": item_region,
                    "abroad_scope": abroad_scope,
                    "job_url": job.job_url,
                    "apply_url": job.apply_url,
                    "posted_at": job.posted_at.isoformat() if job.posted_at else None,
                    "first_seen_at": first_seen_local.isoformat(),
                    "job_status": job.status,
                    "application_status": app_status,
                    "visited": is_visited,
                    "visited_at": (
                        visited_at_dt.astimezone(engine.tz).isoformat()
                        if visited_at_dt
                        else None
                    ),
                    "match_score": score,
                    "priority": ev.evaluation.priority if ev else None,
                    "matched_skills": ev.evaluation.matched_skills if ev else [],
                    "missing_skills": ev.evaluation.missing_skills if ev else [],
                    "ai_reason": ev.evaluation.reason if ev else None,
                    "recommendation": ev.evaluation.recommendation if ev else None,
                    "matched_reasons": rel_rec.matched_reasons if rel_rec else [],
                    "warnings": rel_rec.warnings if rel_rec else [],
                }
            )

        if sort == "newest":
            items.sort(
                key=lambda x: (
                    x["discovered_date"],
                    x["first_seen_at"],
                    _PRIORITY_RANK.get((x["priority"] or "").lower(), 0),
                    x["match_score"] if x["match_score"] is not None else -1,
                ),
                reverse=True,
            )
        else:
            # Sort day-by-day (newest date first), Global Remote first for Abroad, then AI priority & score.
            items.sort(
                key=lambda x: (
                    x["discovered_date"],
                    1 if x["abroad_scope"] == "Global Remote" else 0,
                    _PRIORITY_RANK.get((x["priority"] or "").lower(), 0),
                    x["match_score"] if x["match_score"] is not None else -1,
                    x["first_seen_at"],
                ),
                reverse=True,
            )
        total = len(items)
        sliced = items[offset : offset + max(1, min(limit, 500))]
        return {
            "total": total,
            "today_date": today_date,
            "region_counts": {
                "india": india_cnt + (undated_cnt if include_undated else 0),
                "abroad": abroad_cnt,
            },
            "available_dates": sorted(available_dates_set, reverse=True),
            "date_counts": date_counts,
            "available_sources": [
                {"value": src, "label": _format_portal_name(src)}
                for src in sorted(available_sources_set)
            ],
            "items": sliced,
        }

    return await asyncio.to_thread(_query_sync)


@router.get("/{job_id}")
async def get_job_detail(job_id: str, request: Request) -> dict[str, Any]:
    engine: JobHunterEngine = request.app.state.engine

    def _load_detail() -> dict[str, Any] | None:
        job = engine.repository.find_job_by_id(job_id)
        if job is None:
            return None
        ev = engine.repository.load_evaluations().get(job_id)
        app_rec = engine.repository.load_applications().get(job_id)
        return {
            "job": job.model_dump(mode="json"),
            "evaluation": ev.evaluation.model_dump(mode="json") if ev else None,
            "application": app_rec.model_dump(mode="json") if app_rec else None,
        }

    detail = await asyncio.to_thread(_load_detail)
    if detail is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return detail


@router.post("/{job_id}/visit")
async def mark_job_visited(job_id: str, request: Request) -> dict[str, Any]:
    """Mark a job row as visited when the user clicks Apply or opens the application link."""
    engine: JobHunterEngine = request.app.state.engine
    job = await asyncio.to_thread(engine.repository.find_job_by_id, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    tracker = ApplicationTracker(engine.repository)
    rec = await tracker.mark_visited(job=job)
    return rec.model_dump(mode="json")


@router.post("/{job_id}/status")
async def update_job_status(
    job_id: str, payload: StatusUpdatePayload, request: Request
) -> dict[str, Any]:
    engine: JobHunterEngine = request.app.state.engine
    job = await asyncio.to_thread(engine.repository.find_job_by_id, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    tracker = ApplicationTracker(engine.repository)
    rec = await tracker.update_status(
        job=job, status=payload.status, notes=payload.notes
    )
    return rec.model_dump(mode="json")


@router.post("/{job_id}/prepare")
async def prepare_application_draft(
    job_id: str, payload: PrepareApplicationPayload, request: Request
) -> dict[str, Any]:
    engine: JobHunterEngine = request.app.state.engine
    job = await asyncio.to_thread(engine.repository.find_job_by_id, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    profile = engine.load_candidate_profile()
    if profile is None:
        raise HTTPException(
            status_code=400,
            detail="Candidate profile not found. Parse resumes/resume.pdf first.",
        )
    if not engine.nvidia_client.is_configured:
        raise HTTPException(
            status_code=400,
            detail="NVIDIA_API_KEY is not configured in .env.",
        )

    selector = ResumeSelector(
        engine.settings.resumes_dir, engine.settings.resume_pdf_file
    )
    selected_resume = selector.select_for_job(job)

    cover_gen = CoverLetterGenerator(engine.nvidia_client)
    answer_gen = AnswerGenerator(engine.nvidia_client)

    cover_letter = await cover_gen.generate(job=job, profile=profile)
    answers = await answer_gen.generate(
        job=job,
        profile=profile,
        questions=payload.questions or None,
    )

    draft = ApplicationDraft(
        job_id=job.job_id,
        company=job.company,
        title=job.title,
        selected_resume=str(selected_resume) if selected_resume else None,
        cover_letter=cover_letter,
        answers=answers,
        generated_at=datetime.now(timezone.utc),
    )
    tracker = ApplicationTracker(engine.repository)
    saved = await tracker.save_draft(draft, job)
    return saved.model_dump(mode="json")

