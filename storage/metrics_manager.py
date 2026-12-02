"""JSON-based search performance tracking and query/source efficiency analytics."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from storage.file_manager import FileManager


class SearchMetricsManager:
    """Tracks cumulative & per-run search coverage, speed, failures, and query yields."""

    def __init__(
        self,
        file_manager: FileManager,
        metrics_file: Path,
        runs_file: Path,
    ) -> None:
        self.file_manager = file_manager
        self.metrics_file = metrics_file
        self.runs_file = runs_file
        self._data: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        loaded = self.file_manager.read_json(self.metrics_file, default={})
        if not isinstance(loaded, dict):
            loaded = {}
        loaded.setdefault("total_runs", 0)
        loaded.setdefault("last_run_at", None)
        loaded.setdefault("last_run", {})
        loaded.setdefault("sources", {})
        loaded.setdefault("queries", {})
        loaded.setdefault("top_queries", [])
        loaded.setdefault("low_yield_sources", [])
        return loaded

    def get_summary(self) -> dict[str, Any]:
        """Return current JSON search performance summary."""
        return dict(self._data)

    async def record_cycle(
        self,
        *,
        timestamp: datetime,
        duration_seconds: float,
        targets_succeeded: int,
        targets_failed: int,
        raw_collected: int,
        new_unique: int,
        duplicates_skipped: int,
        eligible_count: int,
        http_requests: int,
        avg_discovery_latency_hours: float | None,
        per_source_stats: dict[str, dict[str, Any]],
        query_stats: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        """Record one search cycle in search_runs.jsonl and update search_metrics.json."""
        total_targets = targets_succeeded + targets_failed
        duplicate_rate_pct = (
            round((duplicates_skipped / raw_collected) * 100.0, 2)
            if raw_collected > 0
            else 0.0
        )
        failure_rate_pct = (
            round((targets_failed / total_targets) * 100.0, 2)
            if total_targets > 0
            else 0.0
        )

        run_record = {
            "timestamp": timestamp.isoformat(),
            "duration_seconds": round(duration_seconds, 3),
            "targets_succeeded": targets_succeeded,
            "targets_failed": targets_failed,
            "failure_rate_pct": failure_rate_pct,
            "raw_collected": raw_collected,
            "new_unique": new_unique,
            "duplicates_skipped": duplicates_skipped,
            "duplicate_rate_pct": duplicate_rate_pct,
            "eligible_count": eligible_count,
            "http_requests": http_requests,
            "avg_discovery_latency_hours": avg_discovery_latency_hours,
            "per_source": per_source_stats,
            "queries": query_stats,
        }

        self._data["total_runs"] = int(self._data.get("total_runs", 0)) + 1
        self._data["last_run_at"] = timestamp.isoformat()
        self._data["last_run"] = run_record

        sources_agg: dict[str, dict[str, Any]] = self._data.setdefault("sources", {})
        for source_name, s in per_source_stats.items():
            prev = sources_agg.get(source_name, {})
            runs = int(prev.get("runs", 0)) + int(s.get("runs", 0))
            failures = int(prev.get("failures", 0)) + int(s.get("failures", 0))
            raw_jobs = int(prev.get("raw_jobs", 0)) + int(s.get("raw_jobs", 0))
            s_new = int(prev.get("new_unique", 0)) + int(s.get("new_unique", 0))
            s_elig = int(prev.get("eligible_jobs", 0)) + int(s.get("eligible_jobs", 0))
            s_dups = int(prev.get("duplicates_skipped", 0)) + int(
                s.get("duplicates_skipped", 0)
            )
            s_reqs = int(prev.get("http_requests", 0)) + int(s.get("http_requests", 0))
            total_dur = round(
                float(prev.get("total_duration_seconds", 0.0))
                + float(s.get("duration_seconds", 0.0)),
                3,
            )

            lat_count = int(prev.get("latency_sample_count", 0)) + int(
                s.get("latency_sample_count", 0)
            )
            lat_sum = float(prev.get("latency_sum_hours", 0.0)) + float(
                s.get("latency_sum_hours", 0.0)
            )

            sources_agg[source_name] = {
                "runs": runs,
                "failures": failures,
                "failure_rate_pct": round((failures / max(1, runs)) * 100.0, 2),
                "raw_jobs": raw_jobs,
                "new_unique": s_new,
                "eligible_jobs": s_elig,
                "duplicates_skipped": s_dups,
                "duplicate_rate_pct": round((s_dups / max(1, raw_jobs)) * 100.0, 2),
                "http_requests": s_reqs,
                "total_duration_seconds": total_dur,
                "avg_duration_seconds": round(total_dur / max(1, runs), 3),
                "latency_sample_count": lat_count,
                "latency_sum_hours": round(lat_sum, 3),
                "avg_discovery_latency_hours": (
                    round(lat_sum / lat_count, 2) if lat_count > 0 else None
                ),
                "yield_rate_pct": round((s_elig / max(1, raw_jobs)) * 100.0, 2),
            }

        queries_agg: dict[str, dict[str, Any]] = self._data.setdefault("queries", {})
        for q_name, q in query_stats.items():
            prev = queries_agg.get(q_name, {})
            q_runs = int(prev.get("runs", 0)) + int(q.get("runs", 0))
            q_failures = int(prev.get("failures", 0)) + int(q.get("failures", 0))
            q_raw = int(prev.get("raw_jobs", 0)) + int(q.get("raw_jobs", 0))
            q_new = int(prev.get("new_unique", 0)) + int(q.get("new_unique", 0))
            q_elig = int(prev.get("eligible_jobs", 0)) + int(q.get("eligible_jobs", 0))
            queries_agg[q_name] = {
                "runs": q_runs,
                "failures": q_failures,
                "raw_jobs": q_raw,
                "new_unique": q_new,
                "eligible_jobs": q_elig,
                "yield_rate_pct": round((q_elig / max(1, q_raw)) * 100.0, 2),
            }

        self._data["top_queries"] = [
            {"query": name, **stats}
            for name, stats in sorted(
                queries_agg.items(),
                key=lambda kv: (kv[1]["eligible_jobs"], kv[1]["new_unique"]),
                reverse=True,
            )[:15]
        ]
        self._data["low_yield_sources"] = [
            {"source": name, **stats}
            for name, stats in sorted(sources_agg.items())
            if (stats["runs"] >= 3 and stats["eligible_jobs"] == 0)
            or stats["failure_rate_pct"] >= 50.0
        ]

        await self.file_manager.append_jsonl(self.runs_file, [run_record])
        await self.file_manager.write_json_atomic(self.metrics_file, self._data)
        return run_record

