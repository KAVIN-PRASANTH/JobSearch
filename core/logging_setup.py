"""Logging configuration using Python logging, Rich console, and rotating files."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from rich.console import Console
from rich.logging import RichHandler


_CONSOLE = Console()


def get_console() -> Console:
    """Return shared Rich console instance."""
    return _CONSOLE


def setup_logging(logs_dir: Path, level: str = "INFO") -> logging.Logger:
    """Configure root logger with Rich console and rotating file output."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_level = getattr(logging, level.upper(), logging.INFO)

    root_logger = logging.getLogger()
    root_logger.setLevel(log_level)

    # Avoid duplicate handlers if called multiple times in tests or CLI.
    for handler in list(root_logger.handlers):
        root_logger.removeHandler(handler)

    rich_handler = RichHandler(
        console=_CONSOLE,
        rich_tracebacks=True,
        show_path=False,
        markup=True,
    )
    rich_handler.setLevel(log_level)
    rich_handler.setFormatter(logging.Formatter("%(message)s", datefmt="%H:%M:%S"))

    file_handler = RotatingFileHandler(
        logs_dir / "job_hunter.log",
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setLevel(log_level)
    file_handler.setFormatter(
        logging.Formatter(
            "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )

    root_logger.addHandler(rich_handler)
    root_logger.addHandler(file_handler)

    # Quiet chatty third-party HTTP loggers unless debugging.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    return logging.getLogger("job_hunter")

