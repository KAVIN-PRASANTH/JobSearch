"""Repository for jobs, evaluations, applications, notifications, and dedup state."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from dateutil import parser as dateutil_parser
from pydantic import ValidationError

from models.evaluation import (
    ApplicationRecord,
    EvaluatedJobRecord,
    NotificationRecord,
)
from models.job import JobRecord, RelevantJobRecord
from storage.file_manager import FileManager


logger = logging.getLogger("job_hunter.repository")


class JobRepository:
    """Coordinates reading and writing normalized jobs, evaluations, and tracking state."""

    def __init__(
        self,
        file_manager: FileManager,
        jobs_file: Path,
        relevant_jobs_file: Path,
        seen_jobs_file: Path,
        failed_jobs_file: Path,
        *,
        undated_new_jobs_file: Path | None = None,
        abroad_jobs_file: Path | None = None,
        evaluations_file: Path | None = None,
        applications_file: Path | None = None,
        notifications_file: Path | None = None,
        pending_ai_file: Path | None = None,
    ) -> None:
        self.file_manager = file_manager
        self.jobs_file = jobs_file
        self.relevant_jobs_file = relevant_jobs_file
        self.seen_jobs_file = seen_jobs_file
        self.failed_jobs_file = failed_jobs_file

        base_dir = jobs_file.parent
        self.undated_new_jobs_file = undated_new_jobs_file or (
            base_dir / "undated_new_jobs.jsonl"
        )
        self.abroad_jobs_file = abroad_jobs_file or (base_dir / "abroad_jobs.jsonl")
        self.evaluations_file = evaluations_file or (base_dir / "evaluations.jsonl")
        self.applications_file = applications_file or (base_dir / "applications.jsonl")
        self.notifications_file = notifications_file or (
            base_dir / "notifications.jsonl"
        )
        self.pending_ai_file = pending_ai_file or (base_dir / "pending_ai.jsonl")
        self._cache: dict[Path, tuple[tuple[int, int] | None, Any]] = {}
        self._summary_lock = threading.Lock()
        self._jobs_summary_cache: dict[str, Any] | None = None

    @staticmethod
    def _file_sig(path: Path) -> tuple[int, int] | None:
        try:
            st = path.stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def _invalidate(self, path: Path) -> None:
        self._cache.pop(path, None)

    def load_jobs(self) -> list[JobRecord]:
        """Load persisted JobRecord objects from jobs.jsonl with mtime/size caching."""
        sig = self._file_sig(self.jobs_file)
        cached = self._cache.get(self.jobs_file)
        if cached is not None and cached[0] == sig:
            return list(cached[1])

        raw_records = self.file_manager.read_jsonl(self.jobs_file)
        jobs: list[JobRecord] = []
        for idx, item in enumerate(raw_records, start=1):
            try:
                jobs.append(JobRecord.model_validate(item))
            except ValidationError as exc:
                logger.warning("Skipping invalid job record #%d: %s", idx, exc)
        self._cache[self.jobs_file] = (self._file_sig(self.jobs_file), jobs)
        return list(jobs)

    async def append_jobs(self, jobs: list[JobRecord]) -> int:
        """Append normalized JobRecord items to jobs.jsonl."""
        payloads = [job.model_dump(mode="json") for job in jobs]
        written = await self.file_manager.append_jsonl(self.jobs_file, payloads)
        self._invalidate(self.jobs_file)
        return written

    async def rewrite_jobs(self, jobs: list[JobRecord]) -> None:
        """Atomically replace jobs.jsonl off the event loop when statuses are updated."""

        def _rewrite_sync() -> None:
            self.jobs_file.parent.mkdir(parents=True, exist_ok=True)
            lines = [
                json.dumps(j.model_dump(mode="json"), ensure_ascii=False, default=str)
                + "\n"
                for j in jobs
            ]
            tmp_path = self.jobs_file.with_name(
                f"{self.jobs_file.name}.{uuid.uuid4().hex}.tmp"
            )
            try:
                with open(tmp_path, "w", encoding="utf-8") as handle:
                    handle.writelines(lines)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_path, self.jobs_file)
            finally:
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass

        async with self.file_manager._lock_for(self.jobs_file):
            await asyncio.to_thread(_rewrite_sync)
        self._invalidate(self.jobs_file)
        with self._summary_lock:
            self._jobs_summary_cache = None

    @staticmethod
    def _parse_first_seen_day(raw_ts: Any, tz: Any) -> str | None:
        if raw_ts is None:
            return None
        try:
            dt = datetime.fromisoformat(str(raw_ts))
        except ValueError:
            try:
                dt = dateutil_parser.isoparse(str(raw_ts))
            except (ValueError, TypeError):
                return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(tz).date().isoformat()

    def get_jobs_overview_stats(self, tz: Any) -> tuple[int, dict[str, int]]:
        """Return (total_jobs, daily_counts) from jobs.jsonl without retaining descriptions in RAM."""
        tz_key = str(tz)
        with self._summary_lock:
            sig = self._file_sig(self.jobs_file)
            if sig is None:
                self._jobs_summary_cache = None
                return 0, {}

            cached_jobs = self._cache.get(self.jobs_file)
            if cached_jobs is not None and cached_jobs[0] == sig:
                daily_from_cache: Counter[str] = Counter()
                for j in cached_jobs[1]:
                    daily_from_cache[j.first_seen_at.astimezone(tz).date().isoformat()] += 1
                result_daily = dict(daily_from_cache)
                self._jobs_summary_cache = {
                    "sig": sig,
                    "size": sig[1],
                    "tz_key": tz_key,
                    "total": len(cached_jobs[1]),
                    "daily": dict(result_daily),
                    "append_safe": True,
                }
                return len(cached_jobs[1]), result_daily

            cache = self._jobs_summary_cache
            if cache is not None and cache["tz_key"] == tz_key:
                if cache["sig"] == sig:
                    return int(cache["total"]), dict(cache["daily"])

                prev_size = int(cache["size"])
                cur_size = sig[1]
                if cache.get("append_safe") and 0 < prev_size <= cur_size:
                    try:
                        with open(self.jobs_file, "rb") as handle:
                            handle.seek(prev_size - 1)
                            prev_last_byte = handle.read(1)
                            if prev_last_byte == b"\n":
                                total = int(cache["total"])
                                daily = Counter(cache["daily"])
                                for raw_line in handle:
                                    line = raw_line.decode("utf-8", errors="ignore").strip()
                                    if not line:
                                        continue
                                    try:
                                        parsed = json.loads(line)
                                    except json.JSONDecodeError:
                                        continue
                                    if not isinstance(parsed, dict) or not parsed.get("job_id"):
                                        continue
                                    d_str = self._parse_first_seen_day(
                                        parsed.get("first_seen_at"), tz
                                    )
                                    if d_str is None:
                                        continue
                                    total += 1
                                    daily[d_str] += 1
                                result_daily = dict(daily)
                                self._jobs_summary_cache = {
                                    "sig": self._file_sig(self.jobs_file),
                                    "size": cur_size,
                                    "tz_key": tz_key,
                                    "total": total,
                                    "daily": dict(result_daily),
                                    "append_safe": True,
                                }
                                return total, result_daily
                    except OSError:
                        pass

            total = 0
            daily = Counter()
            try:
                with open(self.jobs_file, "rb") as handle:
                    for idx, raw_line in enumerate(handle):
                        line = raw_line.decode("utf-8-sig" if idx == 0 else "utf-8", errors="ignore").strip()
                        if not line:
                            continue
                        try:
                            parsed = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(parsed, dict) or not parsed.get("job_id"):
                            continue
                        d_str = self._parse_first_seen_day(
                            parsed.get("first_seen_at"), tz
                        )
                        if d_str is None:
                            continue
                        total += 1
                        daily[d_str] += 1
            except OSError as exc:
                logger.warning("Failed to summarize %s: %s", self.jobs_file, exc)
                return 0, {}

            result_daily = dict(daily)
            final_sig = self._file_sig(self.jobs_file)
            self._jobs_summary_cache = {
                "sig": final_sig,
                "size": final_sig[1] if final_sig else 0,
                "tz_key": tz_key,
                "total": total,
                "daily": dict(result_daily),
                "append_safe": True,
            }
            return total, result_daily

    def find_job_by_id(self, job_id: str) -> JobRecord | None:
        """Find a single JobRecord by job_id without retaining all jobs.jsonl records in RAM."""
        sig = self._file_sig(self.jobs_file)
        cached = self._cache.get(self.jobs_file)
        if cached is not None and cached[0] == sig:
            for job in reversed(cached[1]):
                if job.job_id == job_id:
                    return job
            return None

        if not self.jobs_file.exists():
            return None
        needle = job_id.encode("utf-8")
        matched: JobRecord | None = None
        try:
            with open(self.jobs_file, "rb") as handle:
                for idx, raw_line in enumerate(handle):
                    if needle not in raw_line:
                        continue
                    line = raw_line.decode(
                        "utf-8-sig" if idx == 0 else "utf-8", errors="ignore"
                    ).strip()
                    if not line:
                        continue
                    try:
                        parsed = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(parsed, dict) and parsed.get("job_id") == job_id:
                        try:
                            matched = JobRecord.model_validate(parsed)
                        except ValidationError:
                            continue
        except OSError as exc:
            logger.warning("Failed scanning %s for job %s: %s", self.jobs_file, job_id, exc)
        return matched

    def load_relevant_jobs(self) -> list[RelevantJobRecord]:
        """Load rule-filtered job records from relevant_jobs.jsonl with mtime/size caching."""
        sig = self._file_sig(self.relevant_jobs_file)
        cached = self._cache.get(self.relevant_jobs_file)
        if cached is not None and cached[0] == sig:
            return list(cached[1])

        raw_records = self.file_manager.read_jsonl(self.relevant_jobs_file)
        items: list[RelevantJobRecord] = []
        for item in raw_records:
            try:
                items.append(RelevantJobRecord.model_validate(item))
            except ValidationError:
                continue
        self._cache[self.relevant_jobs_file] = (
            self._file_sig(self.relevant_jobs_file),
            items,
        )
        return list(items)

    async def append_relevant_jobs(self, records: list[RelevantJobRecord]) -> int:
        """Append filtered relevant jobs to relevant_jobs.jsonl."""
        payloads = [record.model_dump(mode="json") for record in records]
        written = await self.file_manager.append_jsonl(
            self.relevant_jobs_file, payloads
        )
        self._invalidate(self.relevant_jobs_file)
        return written

    def load_undated_new_jobs(self) -> list[RelevantJobRecord]:
        """Load post-baseline undated new ATS jobs separately from dated relevant_jobs."""
        sig = self._file_sig(self.undated_new_jobs_file)
        cached = self._cache.get(self.undated_new_jobs_file)
        if cached is not None and cached[0] == sig:
            return list(cached[1])

        raw_records = self.file_manager.read_jsonl(self.undated_new_jobs_file)
        items: list[RelevantJobRecord] = []
        for item in raw_records:
            try:
                items.append(RelevantJobRecord.model_validate(item))
            except ValidationError:
                continue
        self._cache[self.undated_new_jobs_file] = (
            self._file_sig(self.undated_new_jobs_file),
            items,
        )
        return list(items)

    async def append_undated_new_jobs(self, records: list[RelevantJobRecord]) -> int:
        """Append newly discovered post-baseline undated ATS roles to undated_new_jobs.jsonl."""
        if not records:
            return 0
        payloads = [record.model_dump(mode="json") for record in records]
        written = await self.file_manager.append_jsonl(
            self.undated_new_jobs_file, payloads
        )
        self._invalidate(self.undated_new_jobs_file)
        return written

    def load_abroad_jobs(self) -> list[RelevantJobRecord]:
        """Load rule-filtered abroad/global-remote jobs from abroad_jobs.jsonl."""
        sig = self._file_sig(self.abroad_jobs_file)
        cached = self._cache.get(self.abroad_jobs_file)
        if cached is not None and cached[0] == sig:
            return list(cached[1])

        raw_records = self.file_manager.read_jsonl(self.abroad_jobs_file)
        items: list[RelevantJobRecord] = []
        for item in raw_records:
            try:
                items.append(RelevantJobRecord.model_validate(item))
            except ValidationError:
                continue
        self._cache[self.abroad_jobs_file] = (
            self._file_sig(self.abroad_jobs_file),
            items,
        )
        return list(items)

    async def append_abroad_jobs(self, records: list[RelevantJobRecord]) -> int:
        """Append rule-filtered abroad/global-remote jobs to abroad_jobs.jsonl."""
        if not records:
            return 0
        payloads = [record.model_dump(mode="json") for record in records]
        written = await self.file_manager.append_jsonl(
            self.abroad_jobs_file, payloads
        )
        self._invalidate(self.abroad_jobs_file)
        return written

    async def rewrite_relevant_records(
        self, target_file: Path, records: list[RelevantJobRecord]
    ) -> None:
        """Atomically rewrite relevant_jobs/abroad_jobs JSONL off the event loop."""

        def _rewrite_sync() -> None:
            target_file.parent.mkdir(parents=True, exist_ok=True)
            lines = [
                json.dumps(r.model_dump(mode="json"), ensure_ascii=False, default=str)
                + "\n"
                for r in records
            ]
            tmp_path = target_file.with_name(
                f"{target_file.name}.{uuid.uuid4().hex}.tmp"
            )
            try:
                with open(tmp_path, "w", encoding="utf-8") as handle:
                    handle.writelines(lines)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_path, target_file)
            finally:
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass

        async with self.file_manager._lock_for(target_file):
            await asyncio.to_thread(_rewrite_sync)
        self._invalidate(target_file)

    async def compact_irrelevant_descriptions(
        self,
        *,
        keep_days: int = 3,
        max_stub_chars: int = 240,
        reference_time: datetime | None = None,
    ) -> dict[str, int]:
        """Trim oversized descriptions on old rejected jobs while preserving all protected rows."""

        def _prepare_compaction() -> tuple[list[JobRecord], int]:
            jobs = self.load_jobs()
            if not jobs:
                return [], 0

            protected_ids: set[str] = (
                {r.job.job_id for r in self.load_relevant_jobs()}
                | {r.job.job_id for r in self.load_undated_new_jobs()}
                | {r.job.job_id for r in self.load_abroad_jobs()}
                | set(self.load_evaluations().keys())
                | set(self.load_applications().keys())
            )
            now = reference_time or datetime.now(timezone.utc)
            if now.tzinfo is None:
                now = now.replace(tzinfo=timezone.utc)
            cutoff = now - timedelta(days=max(1, keep_days))

            compacted = 0
            for job in jobs:
                if job.job_id in protected_ids:
                    continue
                seen_ts = job.last_seen_at or job.first_seen_at
                if seen_ts.tzinfo is None:
                    seen_ts = seen_ts.replace(tzinfo=timezone.utc)
                if seen_ts > cutoff:
                    continue
                if len(job.description or "") > max_stub_chars + 20:
                    job.description = (
                        job.description[:max_stub_chars].rstrip() + " ... [compacted]"
                    )
                    compacted += 1
            return jobs, compacted

        jobs, compacted = await asyncio.to_thread(_prepare_compaction)
        if not jobs:
            return {"compacted": 0, "total": 0}
        if compacted > 0:
            await self.rewrite_jobs(jobs)
        return {"compacted": compacted, "total": len(jobs)}

    def load_evaluations(self) -> dict[str, EvaluatedJobRecord]:
        """Load AI evaluations indexed by job_id (latest wins) with caching."""
        sig = self._file_sig(self.evaluations_file)
        cached = self._cache.get(self.evaluations_file)
        if cached is not None and cached[0] == sig:
            return dict(cached[1])

        raw_records = self.file_manager.read_jsonl(self.evaluations_file)
        result: dict[str, EvaluatedJobRecord] = {}
        for item in raw_records:
            try:
                rec = EvaluatedJobRecord.model_validate(item)
                result[rec.job_id] = rec
            except ValidationError:
                continue
        self._cache[self.evaluations_file] = (
            self._file_sig(self.evaluations_file),
            result,
        )
        return dict(result)

    async def append_evaluations(self, records: list[EvaluatedJobRecord]) -> int:
        """Append validated AI evaluations to evaluations.jsonl."""
        payloads = [r.model_dump(mode="json") for r in records]
        written = await self.file_manager.append_jsonl(self.evaluations_file, payloads)
        self._invalidate(self.evaluations_file)
        return written

    def load_applications(self) -> dict[str, ApplicationRecord]:
        """Load application tracking records indexed by job_id (latest wins) with caching."""
        sig = self._file_sig(self.applications_file)
        cached = self._cache.get(self.applications_file)
        if cached is not None and cached[0] == sig:
            return dict(cached[1])

        raw_records = self.file_manager.read_jsonl(self.applications_file)
        result: dict[str, ApplicationRecord] = {}
        for item in raw_records:
            try:
                rec = ApplicationRecord.model_validate(item)
                result[rec.job_id] = rec
            except ValidationError:
                continue
        self._cache[self.applications_file] = (
            self._file_sig(self.applications_file),
            result,
        )
        return dict(result)

    async def append_application(self, record: ApplicationRecord) -> int:
        """Append an application state update to applications.jsonl."""
        written = await self.file_manager.append_jsonl(
            self.applications_file, [record.model_dump(mode="json")]
        )
        self._invalidate(self.applications_file)
        return written

    def load_notifications(self) -> list[NotificationRecord]:
        """Load notification delivery records from notifications.jsonl."""
        raw_records = self.file_manager.read_jsonl(self.notifications_file)
        result: list[NotificationRecord] = []
        for item in raw_records:
            try:
                result.append(NotificationRecord.model_validate(item))
            except ValidationError:
                continue
        return result

    async def append_notification(self, record: NotificationRecord) -> int:
        """Append a notification event to notifications.jsonl."""
        return await self.file_manager.append_jsonl(
            self.notifications_file, [record.model_dump(mode="json")]
        )

    def load_pending_ai(self) -> list[JobRecord]:
        """Load jobs queued for NVIDIA AI evaluation retry."""
        raw_records = self.file_manager.read_jsonl(self.pending_ai_file)
        jobs: list[JobRecord] = []
        for item in raw_records:
            try:
                jobs.append(JobRecord.model_validate(item))
            except ValidationError:
                continue
        return jobs

    async def save_pending_ai(self, jobs: list[JobRecord]) -> None:
        """Atomically overwrite the pending AI evaluation queue off the event loop."""

        def _write_sync() -> None:
            self.pending_ai_file.parent.mkdir(parents=True, exist_ok=True)
            lines = [
                json.dumps(j.model_dump(mode="json"), ensure_ascii=False, default=str)
                + "\n"
                for j in jobs
            ]
            tmp_path = self.pending_ai_file.with_name(
                f"{self.pending_ai_file.name}.{uuid.uuid4().hex}.tmp"
            )
            try:
                with open(tmp_path, "w", encoding="utf-8") as handle:
                    handle.writelines(lines)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_path, self.pending_ai_file)
            finally:
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass

        async with self.file_manager._lock_for(self.pending_ai_file):
            await asyncio.to_thread(_write_sync)

    def load_seen_index(self) -> dict[str, Any]:
        """Load seen_jobs.json index if available."""
        data = self.file_manager.read_json(self.seen_jobs_file, default={})
        return data if isinstance(data, dict) else {}

    async def save_seen_index(self, index_data: dict[str, Any]) -> None:
        """Persist seen_jobs.json atomically in compact JSON format."""
        await self.file_manager.write_json_atomic(
            self.seen_jobs_file, index_data, indent=None
        )

    async def record_failure(
        self,
        *,
        source: str,
        target: str,
        error: str,
        timestamp: datetime,
    ) -> None:
        """Append collector failure details to failed_jobs.jsonl."""
        await self.file_manager.append_jsonl(
            self.failed_jobs_file,
            [
                {
                    "timestamp": timestamp.isoformat(),
                    "source": source,
                    "target": target,
                    "error": error,
                }
            ],
        )
