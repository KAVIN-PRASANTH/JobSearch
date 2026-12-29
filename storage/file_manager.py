"""Safe local file I/O with atomic JSON replacement and locked JSONL appends."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any


logger = logging.getLogger("job_hunter.storage")


class FileManager:
    """Handles serialized writes and corruption-resilient reads for local files."""

    def __init__(self) -> None:
        self._locks: dict[Path, asyncio.Lock] = defaultdict(asyncio.Lock)

    def _lock_for(self, path: Path) -> asyncio.Lock:
        return self._locks[path.resolve()]

    def read_json(self, path: Path, default: Any = None) -> Any:
        """Read a JSON file safely, returning default if missing or malformed."""
        if not path.exists():
            return default
        try:
            content = path.read_text(encoding="utf-8-sig").strip()
            if not content:
                return default
            return json.loads(content)
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to read JSON from %s: %s", path, exc)
            return default

    async def write_json_atomic(
        self, path: Path, data: Any, *, indent: int | None = 2
    ) -> None:
        """Write JSON atomically using a temporary file and os.replace off the event loop."""

        def _write_sync() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            if indent is None:
                payload = json.dumps(
                    data, ensure_ascii=False, separators=(",", ":"), default=str
                )
            else:
                payload = json.dumps(data, ensure_ascii=False, indent=indent, default=str)

            tmp_path = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
            try:
                with open(tmp_path, "w", encoding="utf-8") as handle:
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_path, path)
            finally:
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass

        async with self._lock_for(path):
            await asyncio.to_thread(_write_sync)

    def read_jsonl(self, path: Path) -> list[dict[str, Any]]:
        """Read JSONL records line-by-line, skipping malformed lines."""
        if not path.exists():
            return []
        records: list[dict[str, Any]] = []
        try:
            with open(path, "r", encoding="utf-8-sig") as handle:
                for line_no, raw_line in enumerate(handle, start=1):
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        parsed = json.loads(line)
                        if isinstance(parsed, dict):
                            records.append(parsed)
                    except json.JSONDecodeError as exc:
                        logger.warning(
                            "Skipping corrupted JSONL line %d in %s: %s",
                            line_no,
                            path,
                            exc,
                        )
        except OSError as exc:
            logger.warning("Failed to read JSONL file %s: %s", path, exc)
        return records

    async def append_jsonl(self, path: Path, items: list[dict[str, Any]]) -> int:
        """Append records to a JSONL file under an exclusive async lock off the event loop."""
        if not items:
            return 0

        def _append_sync() -> int:
            path.parent.mkdir(parents=True, exist_ok=True)
            lines = [
                json.dumps(item, ensure_ascii=False, default=str) + "\n"
                for item in items
            ]
            with open(path, "a", encoding="utf-8") as handle:
                handle.writelines(lines)
                handle.flush()
                os.fsync(handle.fileno())
            return len(lines)

        async with self._lock_for(path):
            return await asyncio.to_thread(_append_sync)

