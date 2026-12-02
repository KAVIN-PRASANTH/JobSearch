"""Tracks application statuses, drafts, and submitted confirmations in applications.jsonl."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from models.evaluation import (
    ApplicationAnswer,
    ApplicationDraft,
    ApplicationRecord,
    ApplicationStatus,
)
from models.job import JobRecord
from storage.job_repository import JobRepository


class ApplicationTracker:
    """Manages local application drafts and status lifecycle."""

    def __init__(self, repository: JobRepository) -> None:
        self.repository = repository

    def list_all(self) -> list[ApplicationRecord]:
        records = list(self.repository.load_applications().values())
        records.sort(key=lambda r: r.updated_at, reverse=True)
        return records

    def get(self, job_id: str) -> ApplicationRecord | None:
        return self.repository.load_applications().get(job_id)

    async def save_draft(self, draft: ApplicationDraft, job: JobRecord) -> ApplicationRecord:
        existing = self.get(job.job_id)
        record = ApplicationRecord(
            application_id=(existing.application_id if existing else uuid.uuid4().hex[:12]),
            job_id=job.job_id,
            company=job.company,
            title=job.title,
            apply_url=job.apply_url or job.job_url,
            status="drafted",
            visited_at=existing.visited_at if existing else None,
            selected_resume=draft.selected_resume,
            cover_letter=draft.cover_letter,
            answers=draft.answers,
            notes=existing.notes if existing else None,
            updated_at=datetime.now(timezone.utc),
        )
        await self.repository.append_application(record)
        return record

    async def mark_visited(self, *, job: JobRecord) -> ApplicationRecord:
        existing = self.get(job.job_id)
        now = datetime.now(timezone.utc)
        record = ApplicationRecord(
            application_id=(existing.application_id if existing else uuid.uuid4().hex[:12]),
            job_id=job.job_id,
            company=job.company,
            title=job.title,
            apply_url=job.apply_url or job.job_url,
            status=existing.status if existing else "new",
            visited_at=now,
            selected_resume=existing.selected_resume if existing else None,
            cover_letter=existing.cover_letter if existing else None,
            answers=existing.answers if existing else [],
            notes=existing.notes if existing else None,
            updated_at=now,
        )
        await self.repository.append_application(record)
        return record

    async def update_status(
        self,
        *,
        job: JobRecord,
        status: ApplicationStatus,
        notes: str | None = None,
        answers: list[ApplicationAnswer] | None = None,
        cover_letter: str | None = None,
        selected_resume: str | None = None,
    ) -> ApplicationRecord:
        existing = self.get(job.job_id)
        now = datetime.now(timezone.utc)
        visited_at = existing.visited_at if existing else None
        if status == "applied" and visited_at is None:
            visited_at = now
        record = ApplicationRecord(
            application_id=(existing.application_id if existing else uuid.uuid4().hex[:12]),
            job_id=job.job_id,
            company=job.company,
            title=job.title,
            apply_url=job.apply_url or job.job_url,
            status=status,
            visited_at=visited_at,
            selected_resume=(
                selected_resume
                if selected_resume is not None
                else (existing.selected_resume if existing else None)
            ),
            cover_letter=(
                cover_letter
                if cover_letter is not None
                else (existing.cover_letter if existing else None)
            ),
            answers=(
                answers
                if answers is not None
                else (existing.answers if existing else [])
            ),
            notes=notes if notes is not None else (existing.notes if existing else None),
            updated_at=now,
        )
        await self.repository.append_application(record)
        return record

