"""WhatsApp webhook verification & inbound command receiver (Meta Cloud API & Twilio)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from core.engine import JobHunterEngine, load_preferences, load_sources


router = APIRouter()


@router.get("/webhook")
async def verify_meta_webhook(
    request: Request,
    hub_mode: str | None = Query(default=None, alias="hub.mode"),
    hub_verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    hub_challenge: str | None = Query(default=None, alias="hub.challenge"),
) -> PlainTextResponse:
    """Handle Meta WhatsApp Cloud API webhook verification handshake."""
    engine: JobHunterEngine = request.app.state.engine
    if (
        hub_mode == "subscribe"
        and hub_verify_token == engine.settings.whatsapp_webhook_verify_token
        and hub_challenge is not None
    ):
        return PlainTextResponse(content=hub_challenge)
    raise HTTPException(status_code=403, detail="Invalid WhatsApp webhook verification token")


@router.post("/webhook")
async def handle_whatsapp_webhook(request: Request) -> dict[str, Any]:
    """Process inbound WhatsApp commands from Meta Cloud API JSON or Twilio form data."""
    engine: JobHunterEngine = request.app.state.engine
    preferences = load_preferences(engine.settings.preferences_file)
    sources = load_sources(engine.settings.sources_file)
    notif_mgr = engine.build_notification_manager(preferences, sources)

    content_type = request.headers.get("content-type", "").lower()
    inbound_messages: list[tuple[str | None, str]] = []

    if "application/x-www-form-urlencoded" in content_type:
        form = await request.form()
        body = str(form.get("Body") or "").strip()
        sender = str(form.get("From") or "").strip() or None
        if body:
            inbound_messages.append((sender, body))
    else:
        payload = await request.json()
        for entry in payload.get("entry") or []:
            for change in entry.get("changes") or []:
                value = change.get("value") or {}
                for msg in value.get("messages") or []:
                    if msg.get("type") == "text":
                        text_body = ((msg.get("text") or {}).get("body") or "").strip()
                        sender = msg.get("from")
                        if text_body:
                            inbound_messages.append((sender, text_body))

    replies: list[dict[str, str]] = []
    for sender, text_body in inbound_messages:
        reply_text = await notif_mgr.handle_command(text_body, sender=sender)
        replies.append({"sender": sender or "unknown", "reply": reply_text})

    return {"processed": len(replies), "replies": replies}

