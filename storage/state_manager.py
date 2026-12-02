"""Source execution state tracking in source_state.json."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from storage.file_manager import FileManager


class StateManager:
    """Tracks per-source collection timestamps, job counts, and failure status."""

    def __init__(self, file_manager: FileManager, state_file: Path) -> None:
        self.file_manager = file_manager
        self.state_file = state_file
        self._state: dict[str, dict[str, Any]] = self._load()

    def _load(self) -> dict[str, dict[str, Any]]:
        data = self.file_manager.read_json(self.state_file, default={})
        if not isinstance(data, dict):
            return {}
        return {k: v for k, v in data.items() if isinstance(v, dict)}

    def record_success(
        self,
        key: str,
        *,
        timestamp: datetime,
        jobs_fetched: int,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> None:
        """Mark a collector target as healthy after a successful run."""
        prev = self._state.get(key, {})
        entry: dict[str, Any] = {
            "status": "active",
            "last_run_at": timestamp.isoformat(),
            "last_success_at": timestamp.isoformat(),
            "jobs_fetched": jobs_fetched,
            "consecutive_failures": 0,
            "last_error": None,
            "total_runs": prev.get("total_runs", 0) + 1,
        }
        eff_etag = etag if etag is not None else prev.get("etag")
        eff_lm = last_modified if last_modified is not None else prev.get("last_modified")
        if eff_etag:
            entry["etag"] = eff_etag
        if eff_lm:
            entry["last_modified"] = eff_lm
        self._state[key] = entry

    def record_failure(self, key: str, *, timestamp: datetime, error: str) -> None:
        """Mark a collector target as degraded/failing with error diagnostics."""
        prev = self._state.get(key, {})
        failures = prev.get("consecutive_failures", 0) + 1
        self._state[key] = {
            "status": "degraded" if failures < 3 else "failing",
            "last_run_at": timestamp.isoformat(),
            "last_success_at": prev.get("last_success_at"),
            "jobs_fetched": 0,
            "consecutive_failures": failures,
            "last_error": error,
            "total_runs": prev.get("total_runs", 0) + 1,
        }

    async def save(self) -> None:
        """Atomically persist source_state.json."""
        await self.file_manager.write_json_atomic(self.state_file, self._state)

    def get_all(self) -> dict[str, dict[str, Any]]:
        """Return a shallow copy of current source states."""
        return dict(self._state)

