"""WhatsApp notification manager: deduplicated alerts, summaries, and reply commands."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Callable

from models.evaluation import (
    ApplicationStatus,
    EvaluatedJobRecord,
    NotificationRecord,
)
from models.job import JobRecord
from models.preferences import SearchPreferences, WhatsAppSettings
from notifications.message_builder import (
    build_applied_reply,
    build_daily_summary,
    build_instant_alert,
    build_jobs_list_reply,
    build_status_reply,
)
from notifications.whatsapp_client import WhatsAppClient
from storage.job_repository import JobRepository


logger = logging.getLogger("job_hunter.notifications.manager")


class NotificationManager:
    """Manages WhatsApp alerts, history persistence, and inbound bot commands."""

    def __init__(
        self,
        *,
        whatsapp_client: WhatsAppClient,
        repository: JobRepository,
        settings: WhatsAppSettings,
        preferences: SearchPreferences,
        on_pause: Callable[[], None] | None = None,
        on_resume: Callable[[], None] | None = None,
        is_paused: Callable[[], bool] | None = None,
        companies_count_fn: Callable[[], int] | None = None,
    ) -> None:
        self.whatsapp_client = whatsapp_client
        self.repository = repository
        self.settings = settings
        self.preferences = preferences
        self.on_pause = on_pause
        self.on_resume = on_resume
        self.is_paused = is_paused or (lambda: False)
        self.companies_count_fn = companies_count_fn or (lambda: 0)

    def _notified_job_ids(self) -> set[str]:
        return {
            rec.job_id
            for rec in self.repository.load_notifications()
            if rec.status == "sent" and rec.kind in {"instant", "daily_summary"}
        }

    async def notify_high_matches(
        self,
        evaluated_records: list[EvaluatedJobRecord],
        *,
        jobs_by_id: dict[str, JobRecord] | None = None,
    ) -> int:
        """Send instant WhatsApp alerts for eligible jobs >= instant_alert_min_score."""
        if not self.settings.enabled:
            return 0

        already_sent = self._notified_job_ids()
        candidates = [
            rec
            for rec in evaluated_records
            if rec.job_id not in already_sent
            and rec.evaluation.eligible
            and rec.evaluation.match_score >= self.preferences.instant_alert_min_score
        ]
        candidates.sort(key=lambda r: r.evaluation.match_score, reverse=True)
        candidates = candidates[: self.settings.max_instant_alerts_per_cycle]

        sent_count = 0
        for rec in candidates:
            job = (jobs_by_id or {}).get(rec.job_id)
            message = build_instant_alert(rec, job)
            send_res = await self.whatsapp_client.send_text(message)
            now = datetime.now(timezone.utc)
            status = "sent" if send_res.ok else (
                "queued" if not self.whatsapp_client.is_configured else "failed"
            )
            await self.repository.append_notification(
                NotificationRecord(
                    notification_id=uuid.uuid4().hex[:12],
                    job_id=rec.job_id,
                    provider=send_res.provider,
                    kind="instant",
                    status=status,
                    recipient=send_res.recipient,
                    message_preview=message[:200],
                    created_at=now,
                    sent_at=now if send_res.ok else None,
                    error=send_res.error,
                )
            )
            if send_res.ok:
                sent_count += 1
        return sent_count

    async def send_daily_summary(
        self, evaluated_records: list[EvaluatedJobRecord]
    ) -> bool:
        """Send daily WhatsApp summary for medium-match (65-79%) roles."""
        if not self.settings.enabled or not self.settings.include_daily_summary:
            return False

        already_sent = self._notified_job_ids()
        medium = [
            rec
            for rec in evaluated_records
            if rec.job_id not in already_sent
            and rec.evaluation.eligible
            and self.preferences.daily_summary_min_score
            <= rec.evaluation.match_score
            < self.preferences.instant_alert_min_score
        ]
        medium.sort(key=lambda r: r.evaluation.match_score, reverse=True)
        if not medium:
            return False

        message = build_daily_summary(medium)
        send_res = await self.whatsapp_client.send_text(message)
        now = datetime.now(timezone.utc)
        for rec in medium[:15]:
            await self.repository.append_notification(
                NotificationRecord(
                    notification_id=uuid.uuid4().hex[:12],
                    job_id=rec.job_id,
                    provider=send_res.provider,
                    kind="daily_summary",
                    status="sent" if send_res.ok else "failed",
                    recipient=send_res.recipient,
                    message_preview=message[:200],
                    created_at=now,
                    sent_at=now if send_res.ok else None,
                    error=send_res.error,
                )
            )
        return send_res.ok

    async def handle_command(
        self, raw_text: str, *, sender: str | None = None, send_reply: bool = True
    ) -> str:
        """Handle incoming WhatsApp text commands (/jobs, /today, /applied, /status, /pause, /resume, SAVE/APPLIED/IGNORE <id>)."""
        text = raw_text.strip()
        cmd = text.lower()
        reply = ""

        evaluations = list(self.repository.load_evaluations().values())
        evaluations.sort(key=lambda r: r.evaluation.match_score, reverse=True)
        applications = list(self.repository.load_applications().values())
        jobs = self.repository.load_jobs()

        if cmd in {"/status", "status"}:
            applied_count = sum(1 for a in applications if a.status == "applied")
            reply = build_status_reply(
                paused=self.is_paused(),
                companies_count=self.companies_count_fn(),
                total_jobs=len(jobs),
                evaluated_count=len(evaluations),
                applied_count=applied_count,
            )
        elif cmd in {"/pause", "pause"}:
            if self.on_pause:
                self.on_pause()
            reply = "*Job Hunter paused.* Reply `/resume` to restart scheduled collection."
        elif cmd in {"/resume", "resume"}:
            if self.on_resume:
                self.on_resume()
            reply = "*Job Hunter resumed.* Scheduled collection is active."
        elif cmd in {"/jobs", "jobs"}:
            reply = build_jobs_list_reply(evaluations, heading="Top Matching Jobs")
        elif cmd in {"/today", "today"}:
            today = datetime.now().date()
            todays = [
                e for e in evaluations if e.evaluated_at.astimezone().date() == today
            ]
            reply = build_jobs_list_reply(todays, heading="Today's Evaluated Matches")
        elif cmd in {"/applied", "applied"}:
            reply = build_applied_reply(applications)
        elif any(
            cmd.startswith(prefix)
            for prefix in ("save ", "applied ", "ignore ")
        ):
            verb, target_prefix = text.split(maxsplit=1)
            status_map: dict[str, ApplicationStatus] = {
                "save": "saved",
                "applied": "applied",
                "ignore": "ignored",
            }
            new_status = status_map[verb.lower()]
            reply = await self._update_job_status_by_prefix(
                target_prefix.strip(), new_status, jobs
            )
        else:
            reply = (
                "*Job Hunter Commands:*\n"
                "• `/jobs` — Top AI-matched jobs\n"
                "• `/today` — Today's matches\n"
                "• `/applied` — Applications submitted\n"
                "• `/status` — System status\n"
                "• `/pause` / `/resume` — Control scheduler\n"
                "• `SAVE <id>` / `APPLIED <id>` / `IGNORE <id>`"
            )

        if send_reply and self.whatsapp_client.is_configured:
            await self.whatsapp_client.send_text(
                reply, recipient_override=sender
            )
        return reply

    async def _update_job_status_by_prefix(
        self,
        prefix: str,
        status: ApplicationStatus,
        jobs: list[JobRecord],
    ) -> str:
        from models.evaluation import ApplicationRecord

        matched = next(
            (j for j in jobs if j.job_id.startswith(prefix.lower())), None
        )
        if matched is None:
            return f"Could not find a job matching ID prefix `{prefix}`."

        existing = self.repository.load_applications().get(matched.job_id)
        now = datetime.now(timezone.utc)
        record = ApplicationRecord(
            application_id=(existing.application_id if existing else uuid.uuid4().hex[:12]),
            job_id=matched.job_id,
            company=matched.company,
            title=matched.title,
            apply_url=matched.apply_url or matched.job_url,
            status=status,
            selected_resume=existing.selected_resume if existing else None,
            cover_letter=existing.cover_letter if existing else None,
            answers=existing.answers if existing else [],
            updated_at=now,
        )
        await self.repository.append_application(record)
        return f"Updated *{matched.title}* ({matched.company}) to `{status}`."

