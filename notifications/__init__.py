"""WhatsApp notification package (replaces Telegram)."""

from notifications.message_builder import (
    build_applied_reply,
    build_daily_summary,
    build_instant_alert,
    build_jobs_list_reply,
    build_status_reply,
)
from notifications.notification_manager import NotificationManager
from notifications.whatsapp_client import SendResult, WhatsAppClient

__all__ = [
    "NotificationManager",
    "SendResult",
    "WhatsAppClient",
    "build_applied_reply",
    "build_daily_summary",
    "build_instant_alert",
    "build_jobs_list_reply",
    "build_status_reply",
]

