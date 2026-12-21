"""Unit tests for WhatsApp client, notification manager, backup manager, and FastAPI."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from api import create_app
from config.settings import Settings
from core.engine import JobHunterEngine
from models.evaluation import AIEvaluationResult, EvaluatedJobRecord
from models.job import JobRecord
from models.preferences import SearchPreferences, WhatsAppSettings
from notifications import NotificationManager, WhatsAppClient
from storage.backup_manager import BackupManager
from storage.file_manager import FileManager
from storage.job_repository import JobRepository


@pytest.mark.asyncio
async def test_whatsapp_client_meta_and_twilio_delivery() -> None:
    captured: list[tuple[str, dict | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append((str(request.url), None))
        if "graph.facebook.com" in str(request.url):
            return httpx.Response(200, json={"messages": [{"id": "wamid.123"}]})
        return httpx.Response(201, json={"sid": "SM123"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        meta = WhatsAppClient(
            provider="meta",
            recipient_number="+91 98765 43210",
            access_token="tok",
            phone_number_id="1001",
        )
        res_meta = await meta.send_text("Hello Meta", client=http_client)
        assert res_meta.ok and res_meta.provider_message_id == "wamid.123"

        twilio = WhatsAppClient(
            provider="twilio",
            recipient_number="+919876543210",
            twilio_account_sid="AC123",
            twilio_auth_token="secret",
            twilio_from="+14155238886",
        )
        res_tw = await twilio.send_text("Hello Twilio", client=http_client)
        assert res_tw.ok and res_tw.provider_message_id == "SM123"


@pytest.mark.asyncio
async def test_notification_manager_dedupes_alerts_and_handles_commands(tmp_path: Path) -> None:
    fm = FileManager()
    repo = JobRepository(
        file_manager=fm,
        jobs_file=tmp_path / "jobs.jsonl",
        relevant_jobs_file=tmp_path / "relevant.jsonl",
        seen_jobs_file=tmp_path / "seen.json",
        failed_jobs_file=tmp_path / "failed.jsonl",
    )
    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    job = JobRecord(
        job_id="abcdef1234567890",
        external_id="1",
        title="Applied AI Engineer",
        company="Sarvam AI",
        location="Bengaluru",
        source="ashby",
        job_url="https://jobs.ashbyhq.com/sarvam/1",
        first_seen_at=now,
        last_seen_at=now,
    )
    await repo.append_jobs([job])
    evaluated = EvaluatedJobRecord(
        job_id=job.job_id,
        title=job.title,
        company=job.company,
        location=job.location,
        source=job.source,
        job_url=job.job_url,
        apply_url=job.job_url,
        evaluated_at=now,
        evaluation=AIEvaluationResult(
            eligible=True,
            match_score=94,
            priority="excellent",
            experience_match=True,
            matched_skills=["Python", "LLM"],
            missing_skills=["LangGraph"],
            mandatory_requirements_met=True,
            reason="Great match",
            recommendation="APPLY",
        ),
    )
    await repo.append_evaluations([evaluated])

    sent_messages: list[str] = []

    class StubWA(WhatsAppClient):
        @property
        def is_configured(self) -> bool:
            return True

        async def send_text(self, message: str, **_kwargs):
            from notifications.whatsapp_client import SendResult

            sent_messages.append(message)
            return SendResult(ok=True, provider="meta", recipient="919876543210")

    paused_state = {"paused": False}
    mgr = NotificationManager(
        whatsapp_client=StubWA(),
        repository=repo,
        settings=WhatsAppSettings(enabled=True),
        preferences=SearchPreferences(),
        on_pause=lambda: paused_state.update(paused=True),
        on_resume=lambda: paused_state.update(paused=False),
        is_paused=lambda: paused_state["paused"],
        companies_count_fn=lambda: 38,
    )

    first = await mgr.notify_high_matches([evaluated], jobs_by_id={job.job_id: job})
    second = await mgr.notify_high_matches([evaluated], jobs_by_id={job.job_id: job})
    assert first == 1
    assert second == 0
    assert "Applied AI Engineer" in sent_messages[0]

    pause_reply = await mgr.handle_command("/pause", send_reply=False)
    assert paused_state["paused"] is True and "paused" in pause_reply.lower()

    save_reply = await mgr.handle_command("APPLIED abcdef12", send_reply=False)
    assert "applied" in save_reply.lower()
    assert repo.load_applications()[job.job_id].status == "applied"


def test_backup_manager_rotation_and_fastapi_endpoints(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    backups_dir = tmp_path / "backups"
    config_dir.mkdir()
    data_dir.mkdir()
    (config_dir / "companies.json").write_text("[]", encoding="utf-8")
    (config_dir / "preferences.json").write_text("{}", encoding="utf-8")
    (config_dir / "sources.json").write_text("{}", encoding="utf-8")
    (data_dir / "jobs.jsonl").write_text("", encoding="utf-8")

    bm = BackupManager(
        data_dir=data_dir, config_dir=config_dir, backups_dir=backups_dir, max_backups=2
    )
    bm.create_backup(timestamp=datetime(2026, 12, 1, 10, 0, 1))
    bm.create_backup(timestamp=datetime(2026, 12, 1, 10, 0, 2))
    bm.create_backup(timestamp=datetime(2026, 12, 1, 10, 0, 3))
    assert len(list(backups_dir.glob("*.zip"))) == 2

    settings = Settings(
        base_dir=tmp_path,
        config_dir=config_dir,
        data_dir=data_dir,
        raw_data_dir=data_dir / "raw",
        logs_dir=tmp_path / "logs",
        backups_dir=backups_dir,
        resumes_dir=tmp_path / "resumes",
        companies_file=config_dir / "companies.json",
        preferences_file=config_dir / "preferences.json",
        sources_file=config_dir / "sources.json",
        jobs_file=data_dir / "jobs.jsonl",
        relevant_jobs_file=data_dir / "relevant_jobs.jsonl",
        evaluations_file=data_dir / "evaluations.jsonl",
        applications_file=data_dir / "applications.jsonl",
        notifications_file=data_dir / "notifications.jsonl",
        pending_ai_file=data_dir / "pending_ai.jsonl",
        seen_jobs_file=data_dir / "seen_jobs.json",
        source_state_file=data_dir / "source_state.json",
        failed_jobs_file=data_dir / "failed_jobs.jsonl",
        frontend_dist_dir=tmp_path / "frontend" / "dist",
        whatsapp_webhook_verify_token="test-verify",
    )
    settings.ensure_directories()
    engine = JobHunterEngine(settings)
    app = create_app(engine)

    with TestClient(app) as client:
        hlth = client.get("/api/health")
        assert hlth.status_code == 200
        assert hlth.json()["status"] == "ok"

        ov = client.get("/api/system/overview")
        assert ov.status_code == 200
        assert ov.json()["status"] == "running"

        wh = client.get(
            "/api/whatsapp/webhook",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "test-verify",
                "hub.challenge": "998877",
            },
        )
        assert wh.status_code == 200 and wh.text == "998877"

        post_wh = client.post(
            "/api/whatsapp/webhook",
            json={
                "entry": [
                    {
                        "changes": [
                            {
                                "value": {
                                    "messages": [
                                        {
                                            "from": "919876543210",
                                            "type": "text",
                                            "text": {"body": "/status"},
                                        }
                                    ]
                                }
                            }
                        ]
                    }
                ]
            },
        )
        assert post_wh.status_code == 200
        assert post_wh.json()["processed"] == 1

        fav = client.get("/favicon.ico")
        assert fav.status_code == 200
        assert "svg" in fav.headers.get("content-type", "")

