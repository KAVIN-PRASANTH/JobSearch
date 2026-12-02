"""Closed job verification to detect postings removed from official sources."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import httpx

from models.job import JobRecord


logger = logging.getLogger("job_hunter.closed_checker")


class ClosedJobChecker:
    """Marks persisted active jobs as closed when they disappear or return 404/410."""

    def mark_missing_from_active_boards(
        self,
        persisted_jobs: list[JobRecord],
        active_external_keys: set[tuple[str, str, str]],
    ) -> tuple[list[JobRecord], int]:
        """Mark jobs as closed if their (source, company, external_id) vanished in a full board sweep.

        Only companies whose boards were successfully fetched in the current sweep should
        appear in `swept_company_sources` so transient failures never falsely close jobs.
        """
        swept_company_sources = {(src, comp.lower()) for src, comp, _ in active_external_keys}
        closed_count = 0
        updated: list[JobRecord] = []

        for job in persisted_jobs:
            if job.status != "active":
                updated.append(job)
                continue
            comp_key = (job.source, job.company.lower())
            if comp_key in swept_company_sources:
                if (job.source, job.company.lower(), job.external_id) not in active_external_keys:
                    updated.append(job.model_copy(update={"status": "closed"}))
                    closed_count += 1
                    continue
            updated.append(job)

        return updated, closed_count

    async def verify_urls(
        self,
        jobs: list[JobRecord],
        client: httpx.AsyncClient,
        *,
        max_checks: int = 30,
    ) -> tuple[list[JobRecord], int]:
        """Check HTTP status for a bounded batch of active jobs and mark 404/410 as closed."""
        checked = 0
        closed = 0
        now = datetime.now(timezone.utc)
        updated: list[JobRecord] = []

        for job in jobs:
            if job.status != "active" or checked >= max_checks:
                updated.append(job)
                continue
            checked += 1
            try:
                resp = await client.head(job.job_url, follow_redirects=True)
                if resp.status_code == 405:
                    resp = await client.get(job.job_url, follow_redirects=True)
                if resp.status_code in {404, 410}:
                    updated.append(
                        job.model_copy(update={"status": "closed", "last_seen_at": now})
                    )
                    closed += 1
                    continue
            except Exception as exc:
                logger.debug("Closed check failed for %s: %s", job.job_url, exc)
            updated.append(job)

        return updated, closed

