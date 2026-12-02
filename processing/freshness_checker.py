"""Freshness evaluation for discovered jobs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from models.job import JobRecord


@dataclass
class FreshnessResult:
    """Result of checking a job's publication or discovery age."""

    is_fresh: bool
    age_hours: float | None
    used_fallback_timestamp: bool


def check_freshness(
    job: JobRecord,
    *,
    max_age_hours: int = 48,
    reference_time: datetime | None = None,
    require_posted_at: bool = False,
) -> FreshnessResult:
    """Evaluate job age against max_age_hours without inventing missing dates."""
    if require_posted_at and job.posted_at is None:
        return FreshnessResult(
            is_fresh=False,
            age_hours=None,
            used_fallback_timestamp=True,
        )

    now = reference_time or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    timestamp = job.posted_at or job.first_seen_at
    used_fallback = job.posted_at is None
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)

    age_hours = max(0.0, (now - timestamp).total_seconds() / 3600.0)
    return FreshnessResult(
        is_fresh=age_hours <= max_age_hours,
        age_hours=round(age_hours, 2),
        used_fallback_timestamp=used_fallback,
    )

