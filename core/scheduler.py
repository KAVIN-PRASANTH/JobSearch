"""APScheduler background scheduler with overlap guards and adaptive intervals."""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from core.engine import JobHunterEngine, load_sources


logger = logging.getLogger("job_hunter.scheduler")


class JobHunterScheduler:
    """Schedules tiered ATS monitoring, portals, discovery, closed checks, and backups."""

    def __init__(self, engine: JobHunterEngine) -> None:
        self.engine = engine
        self.scheduler = AsyncIOScheduler(
            timezone=str(engine.tz),
            job_defaults={"misfire_grace_time": 30, "coalesce": True},
        )
        self._started = False
        self._inflight_searches: set[str] = set()
        self._base_intervals: dict[str, int] = {}
        self._current_intervals: dict[str, int] = {}
        self._zero_yield_streak: dict[str, int] = {}

    def start(self, *, run_immediately: bool = True) -> None:
        if self._started:
            return
        sources = load_sources(self.engine.settings.sources_file)
        sched = sources.scheduler

        self._base_intervals = {
            "ats_high_priority": sched.high_priority_interval_seconds,
            "ats_standard_priority": sched.standard_interval_seconds,
            "ats_low_priority": 3600,
            "fast_remote_feeds": sched.fast_feeds_interval_seconds,
            "portals_aggregators": sched.portals_interval_seconds,
        }
        self._current_intervals = dict(self._base_intervals)

        self.scheduler.add_job(
            self._run_high_priority,
            "interval",
            seconds=sched.high_priority_interval_seconds,
            id="ats_high_priority",
            replace_existing=True,
            max_instances=1,
        )
        self.scheduler.add_job(
            self._run_standard_priority,
            "interval",
            seconds=sched.standard_interval_seconds,
            id="ats_standard_priority",
            replace_existing=True,
            max_instances=1,
        )
        self.scheduler.add_job(
            self._run_low_priority,
            "interval",
            seconds=3600,
            id="ats_low_priority",
            replace_existing=True,
            max_instances=1,
        )
        self.scheduler.add_job(
            self._run_fast_remote_feeds,
            "interval",
            seconds=sched.fast_feeds_interval_seconds,
            id="fast_remote_feeds",
            replace_existing=True,
            max_instances=1,
        )
        self.scheduler.add_job(
            self._run_portals_and_aggregators,
            "interval",
            seconds=sched.portals_interval_seconds,
            id="portals_aggregators",
            replace_existing=True,
            max_instances=1,
        )
        self.scheduler.add_job(
            self._run_discovery,
            "interval",
            seconds=sched.discovery_interval_seconds,
            id="company_discovery",
            replace_existing=True,
            max_instances=1,
        )
        self.scheduler.add_job(
            self._run_closed_check,
            "interval",
            seconds=sched.closed_check_interval_seconds,
            id="closed_job_check",
            replace_existing=True,
            max_instances=1,
        )
        self.scheduler.add_job(
            self._run_backup,
            "interval",
            seconds=sched.backup_interval_seconds,
            id="local_backup",
            replace_existing=True,
            max_instances=1,
        )

        from core.engine import load_preferences

        prefs = load_preferences(self.engine.settings.preferences_file)
        self.scheduler.add_job(
            self._run_daily_summary,
            "cron",
            hour=prefs.daily_summary_hour_ist,
            minute=0,
            id="whatsapp_daily_summary",
            replace_existing=True,
            max_instances=1,
        )

        self.scheduler.start()
        self._started = True
        logger.info(
            "APScheduler started with %d recurring jobs (adaptive=%s).",
            len(self.scheduler.get_jobs()),
            sched.adaptive_scheduling,
        )

        if run_immediately:
            self.scheduler.add_job(
                self._run_full_once,
                id="initial_startup_cycle",
                replace_existing=True,
            )

    def stop(self) -> None:
        if self._started:
            self.scheduler.shutdown(wait=False)
            self._started = False

    def get_jobs_summary(self) -> list[dict[str, Any]]:
        if not self._started:
            return []
        return [
            {
                "id": job.id,
                "next_run_time": (
                    job.next_run_time.isoformat() if job.next_run_time else None
                ),
                "interval_seconds": self._current_intervals.get(job.id),
                "in_flight": job.id in self._inflight_searches,
            }
            for job in self.scheduler.get_jobs()
        ]

    async def _run_guarded(
        self, search_key: str, runner: Callable[[], Awaitable[Any]]
    ) -> Any:
        """Execute a scheduled search only if the same key is not already in flight."""
        if search_key in self._inflight_searches:
            logger.info("Skipping overlapping search execution for %s.", search_key)
            return None
        self._inflight_searches.add(search_key)
        try:
            return await runner()
        finally:
            self._inflight_searches.discard(search_key)

    def compute_next_interval(
        self, job_id: str, stats: dict[str, Any]
    ) -> int | None:
        """Compute adaptive interval seconds from newly discovered eligible yields."""
        sources = load_sources(self.engine.settings.sources_file)
        sched = sources.scheduler
        if not sched.adaptive_scheduling:
            return None

        base = self._base_intervals.get(job_id) or sched.portals_interval_seconds
        current = self._current_intervals.get(job_id, base)
        relevant = int(stats.get("relevant_count", 0))
        new_unique = int(stats.get("new_unique", 0))

        if relevant >= 3:
            self._zero_yield_streak[job_id] = 0
            next_val = max(sched.min_adaptive_interval_seconds, int(current * 0.75))
        elif relevant > 0 or new_unique >= 25:
            self._zero_yield_streak[job_id] = 0
            next_val = base
        else:
            streak = self._zero_yield_streak.get(job_id, 0) + 1
            self._zero_yield_streak[job_id] = streak
            if streak >= 2:
                next_val = min(sched.max_adaptive_interval_seconds, int(current * 1.25))
            else:
                next_val = current

        next_val = max(
            sched.min_adaptive_interval_seconds,
            min(sched.max_adaptive_interval_seconds, next_val),
        )
        return next_val

    def _adapt_interval(self, job_id: str, stats: dict[str, Any] | None) -> None:
        if not stats:
            return
        next_seconds = self.compute_next_interval(job_id, stats)
        if next_seconds is None:
            return
        prev_seconds = self._current_intervals.get(job_id)
        if prev_seconds == next_seconds:
            return
        self._current_intervals[job_id] = next_seconds
        if self._started:
            try:
                self.scheduler.reschedule_job(
                    job_id, trigger="interval", seconds=next_seconds
                )
                logger.info(
                    "Adaptive scheduler updated %s interval: %ss -> %ss",
                    job_id,
                    prev_seconds,
                    next_seconds,
                )
            except Exception as exc:
                logger.debug("Could not reschedule %s: %s", job_id, exc)

    async def _run_full_once(self) -> None:
        if self.engine.paused:
            return
        await self._run_guarded("initial_startup_cycle", self.engine.run_cycle)

    async def _run_high_priority(self) -> None:
        if self.engine.paused:
            return
        stats = await self._run_guarded(
            "ats_high_priority",
            lambda: self.engine.run_cycle(
                priorities={"high"},
                include_portals=False,
                include_aggregators=False,
            ),
        )
        self._adapt_interval("ats_high_priority", stats)

    async def _run_standard_priority(self) -> None:
        if self.engine.paused:
            return
        stats = await self._run_guarded(
            "ats_standard_priority",
            lambda: self.engine.run_cycle(
                priorities={"medium"},
                include_portals=False,
                include_aggregators=False,
            ),
        )
        self._adapt_interval("ats_standard_priority", stats)

    async def _run_low_priority(self) -> None:
        if self.engine.paused:
            return
        stats = await self._run_guarded(
            "ats_low_priority",
            lambda: self.engine.run_cycle(
                priorities={"low"},
                include_portals=False,
                include_aggregators=False,
            ),
        )
        self._adapt_interval("ats_low_priority", stats)

    async def _run_fast_remote_feeds(self) -> None:
        if self.engine.paused:
            return
        stats = await self._run_guarded(
            "fast_remote_feeds",
            lambda: self.engine.run_cycle(
                include_ats=False,
                include_portals=False,
                include_aggregators=True,
            ),
        )
        self._adapt_interval("fast_remote_feeds", stats)

    async def _run_portals_and_aggregators(self) -> None:
        if self.engine.paused:
            return
        stats = await self._run_guarded(
            "portals_aggregators",
            lambda: self.engine.run_cycle(
                include_ats=False,
                include_portals=True,
                include_aggregators=False,
            ),
        )
        self._adapt_interval("portals_aggregators", stats)

    async def _run_discovery(self) -> None:
        if self.engine.paused:
            return
        await self._run_guarded("company_discovery", self.engine.run_discovery)

    async def _run_closed_check(self) -> None:
        if self.engine.paused:
            return
        await self._run_guarded(
            "closed_job_check", self.engine.run_closed_job_verification
        )

    async def _run_backup(self) -> None:
        await self.engine.run_maintenance()

    async def _run_daily_summary(self) -> None:
        if self.engine.paused:
            return
        await self.engine.send_daily_summary()
