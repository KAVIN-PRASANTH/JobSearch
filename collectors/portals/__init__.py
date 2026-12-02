"""Job portal collectors package."""

from collectors.portals.email_alerts import EmailAlertCollector
from collectors.portals.jobspy import JobSpyCollector
from collectors.portals.telegram_channels import TelegramChannelsCollector

__all__ = ["EmailAlertCollector", "JobSpyCollector", "TelegramChannelsCollector"]
