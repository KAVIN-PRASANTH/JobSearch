"""Automated local backup and retention management for data and config files."""

from __future__ import annotations

import logging
import zipfile
from datetime import datetime
from pathlib import Path


logger = logging.getLogger("job_hunter.backup")


class BackupManager:
    """Creates rotating zip backups of persisted local data and configuration."""

    def __init__(
        self,
        *,
        data_dir: Path,
        config_dir: Path,
        backups_dir: Path,
        max_backups: int = 7,
    ) -> None:
        self.data_dir = data_dir
        self.config_dir = config_dir
        self.backups_dir = backups_dir
        self.max_backups = max(1, max_backups)

    def create_backup(self, *, timestamp: datetime | None = None) -> Path:
        """Archive local JSON/JSONL data and config files, rotating older archives."""
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        now = timestamp or datetime.now()
        archive_name = f"job_hunter_backup_{now.strftime('%Y%m%d_%H%M%S')}.zip"
        archive_path = self.backups_dir / archive_name

        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for folder_label, folder_path in (
                ("data", self.data_dir),
                ("config", self.config_dir),
            ):
                if not folder_path.exists():
                    continue
                for file_path in sorted(folder_path.iterdir()):
                    if file_path.is_file() and file_path.suffix in {".json", ".jsonl"}:
                        zf.write(
                            file_path,
                            arcname=f"{folder_label}/{file_path.name}",
                        )

        self._rotate_backups()
        logger.info("Created local backup: %s", archive_path)
        return archive_path

    def _rotate_backups(self) -> None:
        archives = sorted(
            self.backups_dir.glob("job_hunter_backup_*.zip"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old_archive in archives[self.max_backups :]:
            try:
                old_archive.unlink()
            except OSError as exc:
                logger.warning("Failed to delete old backup %s: %s", old_archive, exc)

