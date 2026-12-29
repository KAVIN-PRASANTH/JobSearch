"""Unified Job Hunter execution engine shared by CLI, scheduler, and API."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from pydantic import ValidationError

from ai.job_analyzer import JobAnalyzer
from ai.job_matcher import JobMatcher
from ai.nvidia_client import NvidiaAIClient
from ai.resume_parser import ResumeParser
from collectors.aggregators import (
    AdzunaCollector,
    CodingChallengesCollector,
    HasJobCollector,
    HimalayasCollector,
    HNHiringCollector,
    JobicyCollector,
    JoobleCollector,
    PythonOrgCollector,
    RemoteOKCollector,
    RemotiveCollector,
    UnstopCollector,
    WeWorkRemotelyCollector,
    WorkingNomadsCollector,
)
from collectors.ats import (
    AshbyCollector,
    DoverCollector,
    GreenhouseCollector,
    LeverCollector,
    PortalATSCollector,
    RecruiteeCollector,
    RipplingCollector,
    SmartRecruitersCollector,
    TeamtailorCollector,
    WorkableCollector,
    WorkdayCollector,
)
from collectors.base import BaseCollector, CollectionOutcome
from collectors.custom import HTMLCareerScraper, PlaywrightCareerScraper
from collectors.portals import (
    EmailAlertCollector,
    JobSpyCollector,
    TelegramChannelsCollector,
)
from config.settings import Settings
from core.rate_limiter import DomainRateLimiter
from discovery import ATSDetector, CompanyFinder, gather_discovery_seeds
from models.candidate import CandidateProfile
from models.company import CompanyConfig
from models.evaluation import EvaluatedJobRecord
from models.job import JobRecord, RawJob, RelevantJobRecord
from models.preferences import SearchPreferences, SourcesConfig
from notifications import NotificationManager, WhatsAppClient
from processing.ai_requirements_tracker import AIRequirementsTracker
from processing.closed_job_checker import ClosedJobChecker
from processing.deduplicator import Deduplicator
from processing.normalizer import JobNormalizer
from processing.rule_filter import (
    _CAREER_PAGE_SOURCES,
    RuleFilter,
    extract_candidate_skill_tokens,
)
from storage.backup_manager import BackupManager
from storage.file_manager import FileManager
from storage.job_repository import JobRepository
from storage.metrics_manager import SearchMetricsManager
from storage.state_manager import StateManager


logger = logging.getLogger("job_hunter.engine")


def load_companies(path: Path) -> list[CompanyConfig]:
    if not path.exists():
        raise FileNotFoundError(f"Companies config not found: {path}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError(f"Expected JSON list in {path}")
    return [CompanyConfig.model_validate(item) for item in raw]


def load_preferences(path: Path) -> SearchPreferences:
    if not path.exists():
        return SearchPreferences()
    raw = json.loads(path.read_text(encoding="utf-8"))
    return SearchPreferences.model_validate(raw)


def load_sources(path: Path) -> SourcesConfig:
    if not path.exists():
        return SourcesConfig()
    raw = json.loads(path.read_text(encoding="utf-8"))
    return SourcesConfig.model_validate(raw)


def build_ats_collectors(sources: SourcesConfig) -> dict[str, BaseCollector]:
    return {
        "greenhouse": GreenhouseCollector(),
        "lever": LeverCollector(),
        "ashby": AshbyCollector(),
        "smartrecruiters": SmartRecruitersCollector(
            fetch_details=sources.ats.smartrecruiters_fetch_details,
            detail_location_keywords=sources.ats.smartrecruiters_detail_locations,
        ),
        "rippling": RipplingCollector(
            fetch_details=sources.ats.smartrecruiters_fetch_details,
            detail_location_keywords=sources.ats.smartrecruiters_detail_locations,
        ),
        "recruitee": RecruiteeCollector(),
        "workable": WorkableCollector(),
        "workday": WorkdayCollector(),
        "zohorecruit": PortalATSCollector("zohorecruit"),
        "pyjamahr": PortalATSCollector("pyjamahr"),
        "darwinbox": PortalATSCollector("darwinbox"),
        "dover": DoverCollector(),
        "teamtailor": TeamtailorCollector(),
        "custom": HTMLCareerScraper(),
    }


class JobHunterEngine:
    """Coordinates collection, normalization, dedup, filtering, AI scoring & WhatsApp alerts."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.tz = ZoneInfo(settings.timezone)
        self.file_manager = FileManager()
        undated_file = (
            settings.undated_new_jobs_file
            if "undated_new_jobs_file" in settings.model_fields_set
            else (settings.jobs_file.parent / "undated_new_jobs.jsonl")
        )
        abroad_file = (
            settings.abroad_jobs_file
            if "abroad_jobs_file" in settings.model_fields_set
            else (settings.jobs_file.parent / "abroad_jobs.jsonl")
        )
        self.repository = JobRepository(
            file_manager=self.file_manager,
            jobs_file=settings.jobs_file,
            relevant_jobs_file=settings.relevant_jobs_file,
            seen_jobs_file=settings.seen_jobs_file,
            failed_jobs_file=settings.failed_jobs_file,
            undated_new_jobs_file=undated_file,
            abroad_jobs_file=abroad_file,
            evaluations_file=settings.evaluations_file,
            applications_file=settings.applications_file,
            notifications_file=settings.notifications_file,
            pending_ai_file=settings.pending_ai_file,
        )
        self.state_manager = StateManager(self.file_manager, settings.source_state_file)
        metrics_file = (
            settings.search_metrics_file
            if "search_metrics_file" in settings.model_fields_set
            else (settings.jobs_file.parent / "search_metrics.json")
        )
        runs_file = (
            settings.search_runs_file
            if "search_runs_file" in settings.model_fields_set
            else (settings.jobs_file.parent / "search_runs.jsonl")
        )
        ai_reqs_file = (
            settings.ai_requirements_file
            if "ai_requirements_file" in settings.model_fields_set
            else (settings.jobs_file.parent / "ai_engineer_requirements.json")
        )
        self.metrics_manager = SearchMetricsManager(
            self.file_manager,
            metrics_file,
            runs_file,
        )
        self.ai_requirements_tracker = AIRequirementsTracker(
            self.file_manager,
            ai_reqs_file,
        )
        self.backup_manager = BackupManager(
            data_dir=settings.data_dir,
            config_dir=settings.config_dir,
            backups_dir=settings.backups_dir,
        )
        fallbacks = [
            *( [settings.nvidia_fallback_model] if settings.nvidia_fallback_model else [] ),
            *settings.nvidia_fallback_models,
        ]
        self.nvidia_client = NvidiaAIClient(
            api_key=settings.nvidia_api_key,
            base_url=settings.nvidia_base_url,
            model=settings.nvidia_model,
            fallback_models=fallbacks,
            reasoning_effort=settings.nvidia_reasoning_effort,
        )
        self.resume_parser = ResumeParser(
            nvidia_client=self.nvidia_client,
            file_manager=self.file_manager,
        )
        self.job_matcher = JobMatcher(nvidia_client=self.nvidia_client)
        self.whatsapp_client = WhatsAppClient(
            provider=settings.whatsapp_provider,
            recipient_number=settings.whatsapp_recipient_number,
            access_token=settings.whatsapp_access_token,
            phone_number_id=settings.whatsapp_phone_number_id,
            api_version=settings.whatsapp_api_version,
            twilio_account_sid=settings.twilio_account_sid,
            twilio_auth_token=settings.twilio_auth_token,
            twilio_from=settings.twilio_whatsapp_from,
        )
        self._paused = False
        self._cycle_lock = asyncio.Lock()
        self._event_subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._dedup_cache: (
            tuple[tuple[int, int] | None, tuple[int, int] | None, Deduplicator] | None
        ) = None

    def subscribe_events(self) -> asyncio.Queue[dict[str, Any]]:
        """Register a listener queue for real-time new-job SSE events."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=100)
        self._event_subscribers.add(queue)
        return queue

    def unsubscribe_events(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        """Remove a closed SSE subscriber queue."""
        self._event_subscribers.discard(queue)

    def publish_event(self, payload: dict[str, Any]) -> None:
        """Broadcast an event non-blockingly to connected dashboard listeners."""
        for queue in list(self._event_subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                pass

    @staticmethod
    def _in_rate_limit_cooldown(
        state_entry: dict[str, Any] | None,
        *,
        now: datetime,
        cooldown_seconds: int,
    ) -> bool:
        """Return True when a failing/rate-limited target is still inside cooldown."""
        if not state_entry or int(state_entry.get("consecutive_failures", 0)) < 1:
            return False
        err = str(state_entry.get("last_error") or "").lower()
        if not any(
            tok in err
            for tok in (
                "429",
                "406",
                "403",
                "404",
                "forbidden",
                "not found",
                "rate limit",
                "rate-limit",
                "recaptcha",
                "blocked",
                "too many requests",
            )
        ):
            return False
        raw_ts = state_entry.get("last_run_at")
        if not raw_ts:
            return False
        try:
            last_run = datetime.fromisoformat(str(raw_ts))
            if last_run.tzinfo is None:
                last_run = last_run.replace(tzinfo=now.tzinfo)
            return (now - last_run).total_seconds() < cooldown_seconds
        except Exception:
            return False

    @property
    def paused(self) -> bool:
        return self._paused

    def pause(self) -> None:
        self._paused = True

    def resume(self) -> None:
        self._paused = False

    def resolve_resume_pdf(self) -> Path | None:
        if self.settings.resume_pdf_file.exists():
            return self.settings.resume_pdf_file
        if self.settings.resumes_dir.exists():
            pdfs = sorted(self.settings.resumes_dir.glob("*.pdf"))
            if pdfs:
                return pdfs[0]
        return None

    async def _acquire_deduplicator(self, *, dry_run: bool) -> Deduplicator:
        """Load or reuse the in-memory Deduplicator off the asyncio event loop."""
        seen_sig = self.repository._file_sig(self.repository.seen_jobs_file)
        jobs_sig = self.repository._file_sig(self.repository.jobs_file)
        if (
            not dry_run
            and self._dedup_cache is not None
            and self._dedup_cache[0] == seen_sig
            and self._dedup_cache[1] == jobs_sig
        ):
            return self._dedup_cache[2]

        def _build_sync() -> Deduplicator:
            dedup = Deduplicator(self.repository.load_seen_index())
            cached_jobs = self.repository._cache.get(self.repository.jobs_file)
            if cached_jobs is not None and cached_jobs[0] == jobs_sig:
                dedup.rebuild_from_jobs(cached_jobs[1])
                return dedup

            if self.repository.jobs_file.exists():
                tz_key = str(self.tz)
                total_rows = 0
                daily_rows: Counter[str] = Counter()
                with self.repository._summary_lock:
                    try:
                        with open(self.repository.jobs_file, "rb") as handle:
                            for idx, raw_line in enumerate(handle):
                                line = raw_line.decode(
                                    "utf-8-sig" if idx == 0 else "utf-8",
                                    errors="ignore",
                                ).strip()
                                if not line:
                                    continue
                                try:
                                    parsed = json.loads(line)
                                except json.JSONDecodeError:
                                    continue
                                if not isinstance(parsed, dict):
                                    continue
                                jid = parsed.get("job_id")
                                if not jid:
                                    continue
                                d_str = self.repository._parse_first_seen_day(
                                    parsed.get("first_seen_at"), self.tz
                                )
                                if d_str is not None:
                                    total_rows += 1
                                    daily_rows[d_str] += 1
                                if jid in dedup.records:
                                    continue
                                try:
                                    job = JobRecord.model_validate(parsed)
                                except ValidationError:
                                    continue
                                dedup._index_job(job)
                        final_sig = self.repository._file_sig(self.repository.jobs_file)
                        self.repository._jobs_summary_cache = {
                            "sig": final_sig,
                            "size": final_sig[1] if final_sig else 0,
                            "tz_key": tz_key,
                            "total": total_rows,
                            "daily": dict(daily_rows),
                            "append_safe": True,
                        }
                    except OSError as exc:
                        logger.warning(
                            "Failed streaming %s for dedup rebuild: %s",
                            self.repository.jobs_file,
                            exc,
                        )
            dedup._preexisting_targets = set(dedup.baselined_targets)
            return dedup

        dedup = await asyncio.to_thread(_build_sync)
        if not dry_run:
            self._dedup_cache = (seen_sig, jobs_sig, dedup)
        return dedup

    def load_candidate_profile(self) -> CandidateProfile | None:
        return self.resume_parser.load_cached_profile(
            self.settings.candidate_profile_file
        )

    async def ensure_candidate_profile(self, *, force: bool = False) -> CandidateProfile | None:
        if not force:
            cached = self.load_candidate_profile()
            if cached is not None:
                return cached
        resume_pdf = self.resolve_resume_pdf()
        if resume_pdf is not None and self.nvidia_client.is_configured:
            return await self.resume_parser.parse_and_save(
                pdf_path=resume_pdf,
                output_path=self.settings.candidate_profile_file,
                force=force,
            )
        return None

    def build_notification_manager(
        self, preferences: SearchPreferences, sources: SourcesConfig
    ) -> NotificationManager:
        return NotificationManager(
            whatsapp_client=self.whatsapp_client,
            repository=self.repository,
            settings=sources.whatsapp,
            preferences=preferences,
            on_pause=self.pause,
            on_resume=self.resume,
            is_paused=lambda: self._paused,
            companies_count_fn=lambda: len(
                [c for c in load_companies(self.settings.companies_file) if c.enabled]
            ),
        )

    async def run_cycle(
        self,
        *,
        include_ats: bool = True,
        ats_only: bool = False,
        jobspy_only: bool = False,
        include_portals: bool = True,
        include_aggregators: bool = True,
        priorities: set[str] | None = None,
        company_filter: str | None = None,
        limit: int | None = None,
        strict_freshness: bool | None = None,
        run_ai: bool = True,
        send_notifications: bool = True,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Run concurrent streaming collection -> normalization -> dedup -> filter -> AI -> metrics cycle."""
        async with self._cycle_lock:
            cycle_started_monotonic = time.monotonic()
            cycle_started = datetime.now(self.tz)
            companies = [
                c for c in load_companies(self.settings.companies_file) if c.enabled
            ]
            if priorities is not None:
                companies = [c for c in companies if c.priority in priorities]
            if company_filter:
                needle = company_filter.strip().lower()
                companies = [
                    c
                    for c in companies
                    if needle in c.company.lower() or needle in c.board_token.lower()
                ]

            state_snapshot = self.state_manager.get_all()
            priority_rank = {"high": 0, "medium": 1, "low": 2}
            companies.sort(
                key=lambda c: (
                    1
                    if state_snapshot.get(f"{c.ats}:{c.board_token}", {}).get("status")
                    == "failing"
                    else 0,
                    priority_rank.get(c.priority, 1),
                    -int(
                        state_snapshot.get(f"{c.ats}:{c.board_token}", {}).get(
                            "jobs_fetched", 0
                        )
                    ),
                    c.company.lower(),
                )
            )
            if limit is not None:
                companies = companies[: max(0, limit)]

            preferences = load_preferences(self.settings.preferences_file)
            sources = load_sources(self.settings.sources_file)

            deduplicator = await self._acquire_deduplicator(dry_run=dry_run)
            if not dry_run:
                # Invalidate until cycle completes cleanly and persists seen_jobs.json.
                self._dedup_cache = None

            normalizer = JobNormalizer(timezone_name=self.settings.timezone)
            candidate_profile = (
                await self.ensure_candidate_profile()
                if (run_ai and not dry_run)
                else self.load_candidate_profile()
            )
            candidate_skills = extract_candidate_skill_tokens(candidate_profile)
            effective_strict = (
                preferences.enforce_freshness
                if strict_freshness is None
                else strict_freshness
            )
            rule_filter = RuleFilter(
                preferences,
                enforce_freshness=effective_strict,
                require_posted_at=True if strict_freshness is True else None,
                candidate_skills=candidate_skills,
            )
            abroad_filter = RuleFilter(
                preferences,
                enforce_freshness=effective_strict,
                require_posted_at=True if strict_freshness is True else None,
                region="abroad",
                candidate_skills=candidate_skills,
            )

            rate_limiter = DomainRateLimiter(
                requests_per_second_per_domain=sources.ats.requests_per_second_per_domain,
                max_concurrent_requests=min(
                    self.settings.max_concurrent_requests,
                    sources.ats.max_concurrent_requests,
                ),
            )
            headers = {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
                )
            }

            raw_collected = 0
            all_new_jobs: list[JobRecord] = []
            duplicates_skipped = 0
            official_upgrades = 0
            relevant_records: list[RelevantJobRecord] = []
            undated_new_records: list[RelevantJobRecord] = []
            abroad_records: list[RelevantJobRecord] = []
            source_counts: Counter[str] = Counter()
            rejection_counts: Counter[str] = Counter()
            succeeded_targets = 0
            failed_targets = 0
            total_http_requests = 0
            global_latency_count = 0
            global_latency_sum = 0.0

            per_source_stats: dict[str, dict[str, Any]] = defaultdict(
                lambda: {
                    "runs": 0,
                    "failures": 0,
                    "raw_jobs": 0,
                    "new_unique": 0,
                    "eligible_jobs": 0,
                    "duplicates_skipped": 0,
                    "http_requests": 0,
                    "duration_seconds": 0.0,
                    "latency_sample_count": 0,
                    "latency_sum_hours": 0.0,
                }
            )
            cycle_query_stats: dict[str, dict[str, int]] = defaultdict(
                lambda: {
                    "runs": 0,
                    "failures": 0,
                    "raw_jobs": 0,
                    "new_unique": 0,
                    "eligible_jobs": 0,
                }
            )

            existing_evals = (
                self.repository.load_evaluations() if (run_ai and not dry_run) else {}
            )
            streamed_evals: dict[str, EvaluatedJobRecord] = {}
            streamed_failed_jobs: list[JobRecord] = []
            stream_ai_sem = asyncio.Semaphore(4)
            streaming_tasks: list[asyncio.Task[Any]] = []
            stream_profile = (
                candidate_profile
                if (run_ai and not dry_run and self.nvidia_client.is_configured)
                else None
            )

            async def _stream_evaluate_one(
                job: JobRecord, item_region: str, prof: CandidateProfile
            ) -> None:
                async with stream_ai_sem:
                    try:
                        ev = await self.job_matcher.evaluate_job(
                            job=job,
                            profile=prof,
                            preferences=preferences,
                            region="abroad" if item_region == "abroad" else "india",
                        )
                        await self.repository.append_evaluations([ev])
                        streamed_evals[job.job_id] = ev
                        if (
                            ev.evaluation.eligible
                            and ev.evaluation.experience_match
                            and ev.evaluation.recommendation != "SKIP"
                        ):
                            self.publish_event(
                                {
                                    "type": "new_job",
                                    "region": item_region,
                                    "job_id": job.job_id,
                                    "title": job.title,
                                    "company": job.company,
                                    "score": ev.evaluation.match_score,
                                }
                            )
                    except Exception as exc:
                        logger.warning(
                            "Streaming AI eval failed for %s (%s); queueing retry: %s",
                            job.title,
                            job.company,
                            exc,
                        )
                        streamed_failed_jobs.append(job)

            async def _process_outcome(outcome: CollectionOutcome) -> None:
                nonlocal raw_collected, duplicates_skipped, official_upgrades
                nonlocal succeeded_targets, failed_targets, total_http_requests
                nonlocal global_latency_count, global_latency_sum

                now = datetime.now(self.tz)
                sname = outcome.source_name
                sstat = per_source_stats[sname]
                sstat["runs"] += 1
                sstat["http_requests"] += max(0, outcome.http_requests)
                sstat["duration_seconds"] = round(
                    sstat["duration_seconds"] + float(outcome.duration_seconds), 3
                )
                total_http_requests += max(0, outcome.http_requests)

                for q_row in outcome.query_stats:
                    q_label = str(q_row.get("query") or "").strip()
                    if not q_label:
                        continue
                    q_entry = cycle_query_stats[q_label]
                    q_entry["runs"] += 1
                    q_entry["raw_jobs"] += int(
                        q_row.get("raw_jobs", q_row.get("raw_count", 0))
                    )
                    if q_row.get("error"):
                        q_entry["failures"] += 1

                if not outcome.ok:
                    failed_targets += 1
                    sstat["failures"] += 1
                    self.state_manager.record_failure(
                        outcome.source_key,
                        timestamp=now,
                        error=outcome.error or "Unknown collector error",
                    )
                    if not dry_run:
                        await self.repository.record_failure(
                            source=outcome.source_name,
                            target=outcome.target_name,
                            error=outcome.error or "Unknown collector error",
                            timestamp=now,
                        )
                    return

                succeeded_targets += 1
                raw_collected += len(outcome.jobs)
                source_counts[sname] += len(outcome.jobs)
                self.state_manager.record_success(
                    outcome.source_key,
                    timestamp=now,
                    jobs_fetched=len(outcome.jobs),
                    etag=outcome.etag,
                    last_modified=outcome.last_modified,
                )
                if outcome.not_modified or not outcome.jobs:
                    return

                def _process_batch_sync() -> tuple[
                    Any, list[RelevantJobRecord], list[RelevantJobRecord], list[RelevantJobRecord], int, float
                ]:
                    normalized_batch = [
                        normalizer.normalize(raw, seen_at=cycle_started)
                        for raw in outcome.jobs
                    ]
                    dedup_res_local = deduplicator.process_batch(normalized_batch)
                    batch_rel_local: list[RelevantJobRecord] = []
                    batch_undated_local: list[RelevantJobRecord] = []
                    batch_abroad_local: list[RelevantJobRecord] = []
                    lat_cnt_local = 0
                    lat_sum_local = 0.0

                    sstat["raw_jobs"] += len(normalized_batch)
                    sstat["new_unique"] += len(dedup_res_local.new_jobs)
                    sstat["duplicates_skipped"] += dedup_res_local.duplicates_skipped

                    for job in dedup_res_local.new_jobs:
                        if job.search_query:
                            cycle_query_stats[job.search_query]["new_unique"] += 1
                        if job.posted_at is not None and job.posted_at <= cycle_started:
                            lat_hours = (
                                cycle_started - job.posted_at
                            ).total_seconds() / 3600.0
                            lat_cnt_local += 1
                            lat_sum_local += lat_hours
                            sstat["latency_sample_count"] += 1
                            sstat["latency_sum_hours"] = round(
                                sstat["latency_sum_hours"] + lat_hours, 3
                            )

                        decision = rule_filter.evaluate(job, reference_time=cycle_started)
                        if decision.passed:
                            rec = RelevantJobRecord(
                                job=job,
                                matched_reasons=decision.reasons,
                                warnings=decision.warnings,
                            )
                            relevant_records.append(rec)
                            batch_rel_local.append(rec)
                            sstat["eligible_jobs"] += 1
                            if job.search_query:
                                cycle_query_stats[job.search_query]["eligible_jobs"] += 1
                        elif (
                            decision.rejected_by == "freshness"
                            and job.posted_at is None
                            and job.date_confidence == "baseline_new_id"
                            and job.source.lower() in _CAREER_PAGE_SOURCES
                        ):
                            rec = RelevantJobRecord(
                                job=job,
                                matched_reasons=decision.reasons
                                or ["Passed role, location & experience criteria"],
                                warnings=[
                                    *decision.warnings,
                                    "Undated ATS · Newly discovered ID after baseline",
                                ],
                            )
                            undated_new_records.append(rec)
                            batch_undated_local.append(rec)
                            rejection_counts["undated_baseline_new"] += 1
                        elif decision.rejected_by:
                            rejection_counts[decision.rejected_by] += 1
                            if decision.rejected_by == "location":
                                abroad_dec = abroad_filter.evaluate(
                                    job, reference_time=cycle_started
                                )
                                if abroad_dec.passed:
                                    rec = RelevantJobRecord(
                                        job=job,
                                        matched_reasons=abroad_dec.reasons,
                                        warnings=abroad_dec.warnings,
                                    )
                                    abroad_records.append(rec)
                                    batch_abroad_local.append(rec)
                    return (
                        dedup_res_local,
                        batch_rel_local,
                        batch_undated_local,
                        batch_abroad_local,
                        lat_cnt_local,
                        lat_sum_local,
                    )

                (
                    dedup_res,
                    batch_rel,
                    batch_undated,
                    batch_abroad,
                    lat_cnt_local,
                    lat_sum_local,
                ) = await asyncio.to_thread(_process_batch_sync)
                all_new_jobs.extend(dedup_res.new_jobs)
                duplicates_skipped += dedup_res.duplicates_skipped
                official_upgrades += dedup_res.official_upgrades
                global_latency_count += lat_cnt_local
                global_latency_sum += lat_sum_local

                if not dry_run and dedup_res.new_jobs:
                    await self.repository.append_jobs(dedup_res.new_jobs)
                    if batch_rel:
                        await self.repository.append_relevant_jobs(batch_rel)
                    if batch_undated:
                        await self.repository.append_undated_new_jobs(batch_undated)
                    if batch_abroad:
                        await self.repository.append_abroad_jobs(batch_abroad)

                    if stream_profile is not None:
                        for r in [*batch_rel, *batch_undated]:
                            if r.job.job_id not in existing_evals and r.job.job_id not in streamed_evals:
                                streaming_tasks.append(
                                    asyncio.create_task(_stream_evaluate_one(r.job, "india", stream_profile))
                                )
                        for r in batch_abroad[:25]:
                            if r.job.job_id not in existing_evals and r.job.job_id not in streamed_evals:
                                streaming_tasks.append(
                                    asyncio.create_task(_stream_evaluate_one(r.job, "abroad", stream_profile))
                                )
                    elif batch_rel or batch_undated or batch_abroad:
                        for region_name, grp in (("india", [*batch_rel, *batch_undated]), ("abroad", batch_abroad)):
                            for r in grp:
                                self.publish_event(
                                    {
                                        "type": "new_job",
                                        "region": region_name,
                                        "job_id": r.job.job_id,
                                        "title": r.job.title,
                                        "company": r.job.company,
                                        "score": None,
                                    }
                                )

            async with httpx.AsyncClient(
                timeout=self.settings.request_timeout_seconds,
                follow_redirects=True,
                headers=headers,
            ) as client:
                collection_tasks: list[Any] = []

                # 1. Company ATS & Custom career collectors (bounded concurrent tasks).
                if include_ats and not jobspy_only and sources.ats.enabled and companies:
                    collectors = build_ats_collectors(sources)
                    browser_scraper = PlaywrightCareerScraper()
                    enabled_platforms = set(sources.ats.platforms)
                    for company in companies:
                        if company.ats not in enabled_platforms:
                            continue
                        comp_state = state_snapshot.get(f"{company.ats}:{company.board_token}")
                        if not company_filter and self._in_rate_limit_cooldown(
                            comp_state, now=cycle_started, cooldown_seconds=2700
                        ):
                            logger.debug(
                                "Skipping %s (%s) during rate-limit cooldown.",
                                company.company,
                                company.ats,
                            )
                            continue
                        if company.ats == "custom" and company.custom_mode == "browser":
                            collection_tasks.append(
                                browser_scraper.collect(company, client, rate_limiter)
                            )
                        else:
                            collector = collectors.get(company.ats)
                            if collector is None:
                                continue
                            if isinstance(
                                collector, (SmartRecruitersCollector, RipplingCollector)
                            ):
                                known_ids = deduplicator.get_known_external_ids(
                                    company.ats, company.company
                                )
                                collection_tasks.append(
                                    collector.collect(
                                        company,
                                        client,
                                        rate_limiter,
                                        known_external_ids=known_ids,
                                    )
                                )
                            elif isinstance(
                                collector,
                                (GreenhouseCollector, LeverCollector, AshbyCollector, DoverCollector),
                            ):
                                collection_tasks.append(
                                    collector.collect(
                                        company,
                                        client,
                                        rate_limiter,
                                        etag=(comp_state or {}).get("etag"),
                                        last_modified=(comp_state or {}).get("last_modified"),
                                    )
                                )
                            else:
                                collection_tasks.append(
                                    collector.collect(company, client, rate_limiter)
                                )

                # 2. Portal collectors (JobSpy + Email Alerts).
                if not ats_only and include_portals:
                    if sources.jobspy.enabled:
                        active_jobspy_sites = [
                            site
                            for site in sources.jobspy.sites
                            if not self._in_rate_limit_cooldown(
                                state_snapshot.get(f"jobspy:{site}"),
                                now=cycle_started,
                                cooldown_seconds=3600,
                            )
                        ]
                        if active_jobspy_sites:
                            jobspy_settings = sources.jobspy.model_copy(
                                update={"sites": active_jobspy_sites}
                            )
                            recovery_sites = {
                                site
                                for site in active_jobspy_sites
                                if state_snapshot.get(f"jobspy:{site}", {}).get("status")
                                in {"degraded", "failing"}
                            } or None
                            jobspy_known: set[str] = set()
                            rotation_runs: dict[str, int] = {}
                            for site in active_jobspy_sites:
                                sname_site = f"jobspy_{site.lower()}"
                                rotation_runs[site.lower()] = int(
                                    state_snapshot.get(f"jobspy:{site}", {}).get("total_runs", 0)
                                )
                                for ext_id in deduplicator.get_known_external_ids(sname_site):
                                    jobspy_known.add(f"{sname_site}:{ext_id}")
                            metrics_queries = self.metrics_manager.get_summary().get("queries") or {}
                            query_yields = {
                                q: float(info.get("yield_rate_pct", 1.0))
                                for q, info in metrics_queries.items()
                                if isinstance(info, dict) and int(info.get("runs", 0)) >= 3
                            }
                            collection_tasks.append(
                                JobSpyCollector().collect(
                                    jobspy_settings,
                                    recovery_sites=recovery_sites,
                                    known_external_ids=jobspy_known or None,
                                    rotation_runs=rotation_runs,
                                    query_yields=query_yields or None,
                                )
                            )
                        else:
                            logger.info(
                                "All JobSpy sites currently in rate-limit cooldown; skipping this cycle."
                            )
                    if not jobspy_only and (
                        sources.email_alerts.enabled
                        or self.settings.email_alerts_enabled
                    ):
                        email_collector = EmailAlertCollector(
                            host=self.settings.imap_host,
                            port=self.settings.imap_port,
                            user=self.settings.imap_user,
                            password=self.settings.imap_password,
                            folder=self.settings.imap_folder,
                        )
                        collection_tasks.append(
                            email_collector.collect(sources.email_alerts)
                        )

                # 3. Free Aggregators, RSS Feeds, Coding Challenges, and Telegram Channels.
                if (
                    not ats_only
                    and not jobspy_only
                    and include_aggregators
                    and sources.aggregators.enabled
                ):
                    agg = sources.aggregators
                    if agg.remoteok_enabled:
                        collection_tasks.append(
                            RemoteOKCollector().collect(client, rate_limiter)
                        )
                    if agg.jobicy_enabled:
                        collection_tasks.append(
                            JobicyCollector().collect(client, rate_limiter)
                        )
                    if agg.remotive_enabled:
                        collection_tasks.append(
                            RemotiveCollector().collect(client, rate_limiter)
                        )
                    if agg.himalayas_enabled:
                        collection_tasks.append(
                            HimalayasCollector().collect(client, rate_limiter)
                        )
                    if agg.weworkremotely_enabled:
                        collection_tasks.append(
                            WeWorkRemotelyCollector().collect(client, rate_limiter)
                        )
                    if getattr(agg, "workingnomads_enabled", True):
                        collection_tasks.append(
                            WorkingNomadsCollector().collect(client, rate_limiter)
                        )
                    if agg.hasjob_enabled:
                        collection_tasks.append(
                            HasJobCollector().collect(client, rate_limiter)
                        )
                    if agg.hn_hiring_enabled:
                        collection_tasks.append(
                            HNHiringCollector().collect(client, rate_limiter)
                        )
                    if agg.python_org_enabled:
                        collection_tasks.append(
                            PythonOrgCollector().collect(client, rate_limiter)
                        )
                    if agg.unstop_enabled and not self._in_rate_limit_cooldown(
                        state_snapshot.get("aggregator:unstop"),
                        now=cycle_started,
                        cooldown_seconds=1800,
                    ):
                        collection_tasks.append(
                            UnstopCollector().collect(client, rate_limiter)
                        )
                    if agg.hackerearth_enabled or agg.hackerrank_enabled:
                        collection_tasks.append(
                            CodingChallengesCollector().collect(
                                client,
                                rate_limiter,
                                hackerearth_enabled=agg.hackerearth_enabled,
                                hackerrank_enabled=agg.hackerrank_enabled,
                            )
                        )
                    if agg.telegram_channels_enabled and agg.telegram_channels:
                        collection_tasks.append(
                            TelegramChannelsCollector().collect(
                                agg.telegram_channels, client, rate_limiter
                            )
                        )
                    if agg.adzuna_enabled:
                        adzuna = AdzunaCollector(
                            self.settings.adzuna_app_id, self.settings.adzuna_app_key
                        )
                        if adzuna.is_configured:
                            adzuna_countries = getattr(agg, "adzuna_countries", None) or [agg.adzuna_country]
                            for ctry in adzuna_countries:
                                collection_tasks.append(
                                    adzuna.collect(
                                        client,
                                        queries=agg.search_queries,
                                        country=ctry,
                                        rate_limiter=rate_limiter,
                                    )
                                )
                    if agg.jooble_enabled:
                        jooble = JoobleCollector(self.settings.jooble_api_key)
                        if jooble.is_configured:
                            collection_tasks.append(
                                jooble.collect(
                                    client,
                                    queries=agg.search_queries,
                                    location=agg.jooble_location,
                                    rate_limiter=rate_limiter,
                                )
                            )

                async def _guarded_collect(coro: Any, label: str) -> Any:
                    t0 = time.monotonic()
                    try:
                        res = await coro
                        elapsed = round(time.monotonic() - t0, 3)
                        if isinstance(res, CollectionOutcome) and res.duration_seconds == 0.0:
                            res.duration_seconds = elapsed
                        elif isinstance(res, list):
                            for item in res:
                                if isinstance(item, CollectionOutcome) and item.duration_seconds == 0.0:
                                    item.duration_seconds = elapsed
                        return res
                    except Exception as exc:
                        logger.warning("Unexpected collector failure (%s): %s", label, exc)
                        return CollectionOutcome(
                            source_key=label,
                            source_name=label.split(":")[0],
                            target_name=label,
                            error=str(exc),
                            duration_seconds=round(time.monotonic() - t0, 3),
                        )

                wrapped_tasks = [
                    _guarded_collect(task, f"task:{idx}")
                    for idx, task in enumerate(collection_tasks)
                ]

                # Stream results immediately as individual independent sources complete.
                for fut in asyncio.as_completed(wrapped_tasks):
                    res = await fut
                    if res is None:
                        continue
                    if isinstance(res, list):
                        for item in res:
                            await _process_outcome(item)
                    else:
                        await _process_outcome(res)

                if streaming_tasks:
                    await asyncio.gather(*streaming_tasks, return_exceptions=True)

            # 4. NVIDIA AI Evaluation (pending_ai retries + un-evaluated catch-up).
            evaluated_records: list[EvaluatedJobRecord] = list(streamed_evals.values())
            ai_failed_jobs: list[JobRecord] = list(streamed_failed_jobs)
            if run_ai and not dry_run:
                profile = candidate_profile or await self.ensure_candidate_profile()
                if profile is not None:
                    already_done = set(existing_evals.keys()) | set(streamed_evals.keys())

                    def _prepare_ai_queues() -> tuple[
                        dict[str, JobRecord], dict[str, JobRecord], list[JobRecord]
                    ]:
                        pending_ai = self.repository.load_pending_ai()
                        ind_map: dict[str, JobRecord] = {}
                        abr_map: dict[str, JobRecord] = {}
                        for j in pending_ai:
                            if j.job_id in already_done:
                                continue
                            if not effective_strict or rule_filter.evaluate(
                                j, reference_time=cycle_started
                            ).passed:
                                ind_map[j.job_id] = j
                            elif abroad_filter.evaluate(
                                j, reference_time=cycle_started
                            ).passed:
                                abr_map[j.job_id] = j
                        for existing_rel in self.repository.load_relevant_jobs():
                            if existing_rel.job.job_id not in already_done:
                                if not effective_strict or rule_filter.evaluate(
                                    existing_rel.job, reference_time=cycle_started
                                ).passed:
                                    ind_map[existing_rel.job.job_id] = existing_rel.job
                        for existing_abroad in self.repository.load_abroad_jobs():
                            if existing_abroad.job.job_id not in already_done:
                                if not effective_strict or abroad_filter.evaluate(
                                    existing_abroad.job, reference_time=cycle_started
                                ).passed:
                                    abr_map[existing_abroad.job.job_id] = (
                                        existing_abroad.job
                                    )
                        for rec in relevant_records:
                            if rec.job.job_id not in already_done:
                                ind_map[rec.job.job_id] = rec.job
                        for rec in undated_new_records:
                            if rec.job.job_id not in already_done:
                                ind_map[rec.job.job_id] = rec.job
                        overflow: list[JobRecord] = []
                        for idx, rec in enumerate(abroad_records):
                            if rec.job.job_id in ind_map or rec.job.job_id in already_done:
                                continue
                            if idx < 40:
                                abr_map[rec.job.job_id] = rec.job
                            else:
                                overflow.append(rec.job)
                        return ind_map, abr_map, overflow

                    india_jobs_map, abroad_jobs_map, abroad_overflow = (
                        await asyncio.to_thread(_prepare_ai_queues)
                    )

                    batch_evaluated_now: list[EvaluatedJobRecord] = []
                    if india_jobs_map:
                        ind_batch = await self.job_matcher.evaluate_batch(
                            jobs=list(india_jobs_map.values()),
                            profile=profile,
                            preferences=preferences,
                            already_evaluated_ids=already_done,
                            max_concurrency=4,
                            region="india",
                        )
                        batch_evaluated_now.extend(ind_batch.evaluated)
                        evaluated_records.extend(ind_batch.evaluated)
                        ai_failed_jobs.extend(ind_batch.failed_jobs)
                    if abroad_jobs_map:
                        abr_batch = await self.job_matcher.evaluate_batch(
                            jobs=list(abroad_jobs_map.values()),
                            profile=profile,
                            preferences=preferences,
                            already_evaluated_ids=already_done,
                            max_concurrency=4,
                            region="abroad",
                        )
                        batch_evaluated_now.extend(abr_batch.evaluated)
                        evaluated_records.extend(abr_batch.evaluated)
                        ai_failed_jobs.extend(abr_batch.failed_jobs)
                    ai_failed_jobs.extend(abroad_overflow)

                    if batch_evaluated_now:
                        await self.repository.append_evaluations(batch_evaluated_now)
                        for ev in batch_evaluated_now:
                            if (
                                ev.evaluation.eligible
                                and ev.evaluation.experience_match
                                and ev.evaluation.recommendation != "SKIP"
                            ):
                                self.publish_event(
                                    {
                                        "type": "new_job",
                                        "region": "abroad" if ev.job_id in abroad_jobs_map else "india",
                                        "job_id": ev.job_id,
                                        "title": ev.title,
                                        "company": ev.company,
                                        "score": ev.evaluation.match_score,
                                    }
                                )
                    await self.repository.save_pending_ai(ai_failed_jobs)
                    if self.nvidia_client.is_configured and evaluated_records:
                        self.state_manager.record_success(
                            "ai:nvidia",
                            timestamp=datetime.now(self.tz),
                            jobs_fetched=len(evaluated_records),
                        )

            # 5. WhatsApp Instant Notifications for High Matches.
            whatsapp_sent = 0
            if send_notifications and evaluated_records and not dry_run:
                notif_mgr = self.build_notification_manager(preferences, sources)
                jobs_by_id = {
                    r.job.job_id: r.job
                    for r in [*relevant_records, *undated_new_records, *abroad_records]
                }
                whatsapp_sent = await notif_mgr.notify_high_matches(
                    evaluated_records, jobs_by_id=jobs_by_id
                )

            cycle_duration = round(time.monotonic() - cycle_started_monotonic, 3)
            avg_latency_hours = (
                round(global_latency_sum / global_latency_count, 2)
                if global_latency_count > 0
                else None
            )

            run_metrics = None
            if not dry_run:
                if (
                    all_new_jobs
                    or duplicates_skipped > 0
                    or official_upgrades > 0
                    or not self.repository.seen_jobs_file.exists()
                ):
                    await self.repository.save_seen_index(deduplicator.export_index())
                self._dedup_cache = (
                    self.repository._file_sig(self.repository.seen_jobs_file),
                    self.repository._file_sig(self.repository.jobs_file),
                    deduplicator,
                )
                await self.state_manager.save()
                await self.ai_requirements_tracker.update(
                    jobs=all_new_jobs,
                    evaluations=evaluated_records,
                    profile=self.load_candidate_profile(),
                    tz_name=self.settings.timezone,
                )
                run_metrics = await self.metrics_manager.record_cycle(
                    timestamp=cycle_started,
                    duration_seconds=cycle_duration,
                    targets_succeeded=succeeded_targets,
                    targets_failed=failed_targets,
                    raw_collected=raw_collected,
                    new_unique=len(all_new_jobs),
                    duplicates_skipped=duplicates_skipped,
                    eligible_count=len(relevant_records),
                    http_requests=total_http_requests,
                    avg_discovery_latency_hours=avg_latency_hours,
                    per_source_stats={k: dict(v) for k, v in per_source_stats.items()},
                    query_stats={k: dict(v) for k, v in cycle_query_stats.items()},
                )

            return {
                "targets_succeeded": succeeded_targets,
                "targets_failed": failed_targets,
                "raw_collected": raw_collected,
                "new_unique": len(all_new_jobs),
                "duplicates_skipped": duplicates_skipped,
                "official_upgrades": official_upgrades,
                "relevant_count": len(relevant_records),
                "undated_new_count": len(undated_new_records),
                "abroad_count": len(abroad_records),
                "relevant_records": relevant_records,
                "ai_evaluated_count": len(evaluated_records),
                "ai_queued_count": len(ai_failed_jobs),
                "whatsapp_sent": whatsapp_sent,
                "duration_seconds": cycle_duration,
                "http_requests": total_http_requests,
                "avg_discovery_latency_hours": avg_latency_hours,
                "source_counts": dict(source_counts),
                "rejection_counts": dict(rejection_counts),
                "run_metrics": run_metrics,
            }

    async def run_discovery(
        self, max_companies_override: int | None = None
    ) -> list[CompanyConfig]:
        """Run Company Discovery Engine across directories and seed URLs."""
        sources = load_sources(self.settings.sources_file)
        if not sources.discovery.enabled:
            return []

        analyzer = JobAnalyzer(self.nvidia_client)
        # Skip per-site LLM HTML classification during bulk directory scans; rely on deterministic pattern+API checks.
        detector = ATSDetector(ai_classifier=None)
        finder = CompanyFinder(
            ats_detector=detector,
            file_manager=self.file_manager,
            max_concurrency=18,
        )
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
        }
        async with httpx.AsyncClient(
            timeout=8.0, follow_redirects=True, headers=headers
        ) as client:
            candidates = await gather_discovery_seeds(
                configured_urls=sources.discovery.seed_urls,
                client=client,
                use_yc_oss=sources.discovery.use_yc_oss_directory,
            )
            if len(candidates) <= 20 and self.nvidia_client.is_configured:
                detector.ai_classifier = analyzer.detect_ats_from_html
            newly_added = await finder.discover_and_update(
                candidates=candidates,
                companies_file=self.settings.companies_file,
                client=client,
                max_companies=max_companies_override
                or sources.discovery.max_companies_per_run,
            )
            await self.rebalance_company_priorities()
            return newly_added

    async def rebalance_company_priorities(self) -> dict[str, int]:
        """Promote TN/Bengaluru & Global-Remote companies to high; demote non-matching boards."""
        companies = load_companies(self.settings.companies_file)
        if not companies:
            return {"promoted": 0, "demoted": 0}

        target_tokens = (
            "india",
            "bengaluru",
            "bangalore",
            "chennai",
            "coimbatore",
            "madurai",
            "trichy",
            "tiruchirappalli",
            "salem",
            "hosur",
            "vellore",
            "karnataka",
            "tamil nadu",
            "anywhere",
            "worldwide",
            "remote, global",
            "global remote",
        )

        def _count_company_locations() -> tuple[Counter[str], Counter[str]] | None:
            sig = self.repository._file_sig(self.repository.jobs_file)
            cached = self.repository._cache.get(self.repository.jobs_file)
            tot: Counter[str] = Counter()
            tgt: Counter[str] = Counter()
            if cached is not None and cached[0] == sig:
                if not cached[1]:
                    return None
                for job in cached[1]:
                    comp_key = job.company.strip().lower()
                    tot[comp_key] += 1
                    loc = (job.location or "").lower()
                    if any(tok in loc for tok in target_tokens):
                        tgt[comp_key] += 1
                return tot, tgt

            if not self.repository.jobs_file.exists():
                return None
            any_rows = False
            try:
                with open(self.repository.jobs_file, "rb") as handle:
                    for idx, raw_line in enumerate(handle):
                        line = raw_line.decode(
                            "utf-8-sig" if idx == 0 else "utf-8", errors="ignore"
                        ).strip()
                        if not line:
                            continue
                        try:
                            parsed = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(parsed, dict):
                            continue
                        comp_val = str(parsed.get("company") or "").strip().lower()
                        if not comp_val:
                            continue
                        any_rows = True
                        tot[comp_val] += 1
                        loc = str(parsed.get("location") or "").lower()
                        if any(tok in loc for tok in target_tokens):
                            tgt[comp_val] += 1
            except OSError:
                return None
            return (tot, tgt) if any_rows else None

        counts_res = await asyncio.to_thread(_count_company_locations)
        if not counts_res:
            return {"promoted": 0, "demoted": 0}
        total_by_company, target_by_company = counts_res

        promoted = 0
        demoted = 0
        for comp in companies:
            key = comp.company.strip().lower()
            if comp.ats in {"workday", "workable"}:
                if comp.priority != "low":
                    comp.priority = "low"
                    comp.check_interval_seconds = 3600
                    demoted += 1
            elif target_by_company[key] > 0:
                if comp.priority != "high":
                    comp.priority = "high"
                    comp.check_interval_seconds = 180
                    promoted += 1
            elif total_by_company[key] >= 25:
                if comp.priority != "low":
                    comp.priority = "low"
                    comp.check_interval_seconds = 3600
                    demoted += 1

        if promoted or demoted:
            await self.file_manager.write_json_atomic(
                self.settings.companies_file,
                [c.model_dump(mode="json") for c in companies],
            )
        return {"promoted": promoted, "demoted": demoted}

    async def run_closed_job_verification(self) -> int:
        """Verify active jobs and mark closed/removed postings."""
        jobs = await asyncio.to_thread(self.repository.load_jobs)
        if not jobs:
            return 0
        checker = ClosedJobChecker()
        async with httpx.AsyncClient(
            timeout=self.settings.request_timeout_seconds, follow_redirects=True
        ) as client:
            updated, closed_count = await checker.verify_urls(jobs, client, max_checks=40)
        if closed_count > 0:
            await self.repository.rewrite_jobs(updated)
        return closed_count

    async def send_daily_summary(self) -> bool:
        preferences = load_preferences(self.settings.preferences_file)
        sources = load_sources(self.settings.sources_file)
        evaluations = await asyncio.to_thread(
            lambda: list(self.repository.load_evaluations().values())
        )
        notif_mgr = self.build_notification_manager(preferences, sources)
        return await notif_mgr.send_daily_summary(evaluations)

    def create_backup(self) -> Path:
        return self.backup_manager.create_backup()

    async def run_maintenance(self) -> Path:
        """Compact oversized old irrelevant job descriptions and write daily backup."""
        stats = await self.repository.compact_irrelevant_descriptions()
        if stats.get("compacted", 0) > 0:
            logger.info(
                "Compacted %d stale irrelevant descriptions out of %d stored jobs.",
                stats["compacted"],
                stats["total"],
            )
        return await asyncio.to_thread(self.create_backup)
