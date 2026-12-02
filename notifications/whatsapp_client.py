"""WhatsApp delivery client supporting Meta Cloud API (official) and Twilio."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import httpx
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)


logger = logging.getLogger("job_hunter.notifications.whatsapp")


class RetryableWhatsAppError(RuntimeError):
    """Raised on transient HTTP 429 or 5xx errors from WhatsApp providers."""


@dataclass
class SendResult:
    """Delivery outcome for a WhatsApp message."""

    ok: bool
    provider: str
    recipient: str
    error: str | None = None
    provider_message_id: str | None = None


def normalize_phone_digits(number: str) -> str:
    """Strip prefixes/spaces for Meta Cloud API (e.g. +91 9876543210 -> 919876543210)."""
    cleaned = number.strip().removeprefix("whatsapp:")
    return re.sub(r"[^\d]", "", cleaned)


def format_twilio_whatsapp(number: str) -> str:
    """Format E.164 phone number with whatsapp: prefix for Twilio API."""
    stripped = number.strip()
    if stripped.startswith("whatsapp:"):
        return stripped
    digits = re.sub(r"[^\d+]", "", stripped)
    if not digits.startswith("+"):
        digits = f"+{digits}"
    return f"whatsapp:{digits}"


class WhatsAppClient:
    """Sends WhatsApp notifications via Meta Cloud API or Twilio WhatsApp API."""

    def __init__(
        self,
        *,
        provider: str = "meta",
        recipient_number: str | None = None,
        access_token: str | None = None,
        phone_number_id: str | None = None,
        api_version: str = "v21.0",
        twilio_account_sid: str | None = None,
        twilio_auth_token: str | None = None,
        twilio_from: str | None = None,
    ) -> None:
        self.provider = (provider or "meta").strip().lower()
        self.recipient_number = (recipient_number or "").strip()
        self.access_token = (access_token or "").strip()
        self.phone_number_id = (phone_number_id or "").strip()
        self.api_version = api_version.strip()
        self.twilio_account_sid = (twilio_account_sid or "").strip()
        self.twilio_auth_token = (twilio_auth_token or "").strip()
        self.twilio_from = (twilio_from or "").strip()

    @property
    def is_configured(self) -> bool:
        if not self.recipient_number:
            return False
        if self.provider == "twilio":
            return bool(
                self.twilio_account_sid
                and self.twilio_auth_token
                and self.twilio_from
            )
        return bool(self.access_token and self.phone_number_id)

    async def send_text(
        self,
        message: str,
        *,
        recipient_override: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> SendResult:
        """Deliver a WhatsApp text message with exponential backoff retries."""
        recipient = (recipient_override or self.recipient_number).strip()
        if not recipient or not self.is_configured:
            return SendResult(
                ok=False,
                provider=self.provider,
                recipient=recipient or "unconfigured",
                error="WhatsApp credentials not configured in .env",
            )

        own_client = client is None
        http_client = client or httpx.AsyncClient(timeout=20.0)
        try:
            async for attempt in AsyncRetrying(
                reraise=True,
                stop=stop_after_attempt(3),
                wait=wait_exponential(multiplier=1, min=1, max=8),
                retry=retry_if_exception_type(
                    (httpx.TimeoutException, httpx.TransportError, RetryableWhatsAppError)
                ),
            ):
                with attempt:
                    if self.provider == "twilio":
                        return await self._send_twilio(http_client, recipient, message)
                    return await self._send_meta(http_client, recipient, message)
        except Exception as exc:
            logger.warning("WhatsApp delivery failed via %s: %s", self.provider, exc)
            return SendResult(
                ok=False,
                provider=self.provider,
                recipient=recipient,
                error=str(exc),
            )
        finally:
            if own_client:
                await http_client.aclose()

        return SendResult(
            ok=False,
            provider=self.provider,
            recipient=recipient,
            error="Unknown WhatsApp delivery failure",
        )

    async def _send_meta(
        self, client: httpx.AsyncClient, recipient: str, message: str
    ) -> SendResult:
        url = (
            f"https://graph.facebook.com/{self.api_version}/"
            f"{self.phone_number_id}/messages"
        )
        to_digits = normalize_phone_digits(recipient)
        resp = await client.post(
            url,
            headers={
                "Authorization": f"Bearer {self.access_token}",
                "Content-Type": "application/json",
            },
            json={
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": to_digits,
                "type": "text",
                "text": {"preview_url": True, "body": message[:4096]},
            },
        )
        if resp.status_code == 429 or resp.status_code >= 500:
            raise RetryableWhatsAppError(
                f"Meta API HTTP {resp.status_code}: {resp.text}"
            )
        resp.raise_for_status()
        data = resp.json()
        msg_id = None
        if isinstance(data.get("messages"), list) and data["messages"]:
            msg_id = data["messages"][0].get("id")
        return SendResult(
            ok=True,
            provider="meta",
            recipient=to_digits,
            provider_message_id=msg_id,
        )

    async def _send_twilio(
        self, client: httpx.AsyncClient, recipient: str, message: str
    ) -> SendResult:
        url = (
            f"https://api.twilio.com/2010-04-01/Accounts/"
            f"{self.twilio_account_sid}/Messages.json"
        )
        to_addr = format_twilio_whatsapp(recipient)
        from_addr = format_twilio_whatsapp(self.twilio_from)
        resp = await client.post(
            url,
            auth=(self.twilio_account_sid, self.twilio_auth_token),
            data={"From": from_addr, "To": to_addr, "Body": message[:1600]},
        )
        if resp.status_code == 429 or resp.status_code >= 500:
            raise RetryableWhatsAppError(
                f"Twilio API HTTP {resp.status_code}: {resp.text}"
            )
        resp.raise_for_status()
        data = resp.json()
        return SendResult(
            ok=True,
            provider="twilio",
            recipient=to_addr,
            provider_message_id=data.get("sid"),
        )

