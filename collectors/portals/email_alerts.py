"""Official job alert email collector via IMAP (LinkedIn, Naukri, Wellfound, Foundit, Cutshort)."""

from __future__ import annotations

import asyncio
import email
import imaplib
import logging
import re
from email.header import decode_header
from email.message import Message
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from collectors.base import CollectionOutcome
from models.job import RawJob
from models.preferences import EmailAlertsSettings


logger = logging.getLogger("job_hunter.collectors.email_alerts")

_SOURCE_PATTERNS: list[tuple[str, tuple[str, ...]]] = [
    ("email_linkedin", ("linkedin.com",)),
    ("email_naukri", ("naukri.com",)),
    ("email_wellfound", ("wellfound.com", "angel.co")),
    ("email_foundit", ("foundit.in", "monsterindia.com")),
    ("email_cutshort", ("cutshort.io",)),
]

_JOB_LINK_HINTS = (
    "/jobs/view",
    "/job-listings",
    "/jobs/",
    "/job/",
    "/j/",
    "naukri.com",
    "linkedin.com/comm/jobs",
    "wellfound.com/jobs",
    "foundit.in/job",
    "cutshort.io/job",
)


def _decode_mime_header(value: str | None) -> str:
    if not value:
        return ""
    parts = decode_header(value)
    decoded: list[str] = []
    for chunk, charset in parts:
        if isinstance(chunk, bytes):
            decoded.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            decoded.append(str(chunk))
    return "".join(decoded)


def _detect_source_from_sender(sender: str) -> str:
    low = sender.lower()
    for name, domains in _SOURCE_PATTERNS:
        if any(dom in low for dom in domains):
            return name
    return "email_alert"


class EmailAlertCollector:
    """Fetches and parses official job alert emails from an IMAP inbox."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        user: str | None,
        password: str | None,
        folder: str = "INBOX",
    ) -> None:
        self.host = host
        self.port = port
        self.user = (user or "").strip()
        self.password = (password or "").strip()
        self.folder = folder

    @property
    def is_configured(self) -> bool:
        return bool(self.user and self.password)

    async def collect(
        self, settings: EmailAlertsSettings
    ) -> CollectionOutcome | None:
        if not settings.enabled or not self.is_configured:
            logger.debug("Email alert collector disabled or missing IMAP credentials.")
            return None

        return await asyncio.to_thread(self._collect_sync, settings)

    def _collect_sync(self, settings: EmailAlertsSettings) -> CollectionOutcome:
        jobs: list[RawJob] = []
        try:
            with imaplib.IMAP4_SSL(self.host, self.port) as imap:
                imap.login(self.user, self.password)
                imap.select(self.folder, readonly=True)
                criteria = "UNSEEN" if settings.unread_only else "ALL"
                status, data = imap.search(None, criteria)
                if status != "OK" or not data or not data[0]:
                    return CollectionOutcome(
                        source_key="portal:email_alerts",
                        source_name="email_alerts",
                        target_name="Email Alerts",
                        jobs=[],
                    )

                msg_ids = data[0].split()[-settings.max_emails_per_run :]
                for msg_id in msg_ids:
                    res_status, msg_data = imap.fetch(msg_id, "(RFC822)")
                    if res_status != "OK" or not msg_data:
                        continue
                    for part in msg_data:
                        if isinstance(part, tuple) and len(part) >= 2:
                            msg = email.message_from_bytes(part[1])
                            jobs.extend(self.parse_email_message(msg, settings))

            return CollectionOutcome(
                source_key="portal:email_alerts",
                source_name="email_alerts",
                target_name="Email Alerts",
                jobs=jobs,
            )
        except Exception as exc:
            logger.warning("Email alerts collection failed: %s", exc)
            return CollectionOutcome(
                source_key="portal:email_alerts",
                source_name="email_alerts",
                target_name="Email Alerts",
                error=str(exc),
            )

    @classmethod
    def parse_email_message(
        cls, msg: Message, settings: EmailAlertsSettings
    ) -> list[RawJob]:
        """Extract job listings from an official alert email (testable standalone)."""
        sender = _decode_mime_header(msg.get("From"))
        subject = _decode_mime_header(msg.get("Subject"))
        date_hdr = msg.get("Date")

        if settings.allowed_senders and not any(
            allowed.lower() in sender.lower() for allowed in settings.allowed_senders
        ):
            return []

        source = _detect_source_from_sender(sender)
        html_body, text_body = cls._extract_bodies(msg)
        if not html_body and not text_body:
            return []

        return cls._parse_html_or_text(
            html_body=html_body,
            text_body=text_body,
            source=source,
            subject=subject,
            posted_at=date_hdr,
        )

    @staticmethod
    def _extract_bodies(msg: Message) -> tuple[str, str]:
        html_parts: list[str] = []
        text_parts: list[str] = []

        if msg.is_multipart():
            for part in msg.walk():
                ctype = part.get_content_type()
                if part.get_content_disposition() == "attachment":
                    continue
                payload = part.get_payload(decode=True)
                if not payload:
                    continue
                charset = part.get_content_charset() or "utf-8"
                decoded = payload.decode(charset, errors="replace")
                if ctype == "text/html":
                    html_parts.append(decoded)
                elif ctype == "text/plain":
                    text_parts.append(decoded)
        else:
            payload = msg.get_payload(decode=True)
            if payload:
                charset = msg.get_content_charset() or "utf-8"
                decoded = payload.decode(charset, errors="replace")
                if msg.get_content_type() == "text/html":
                    html_parts.append(decoded)
                else:
                    text_parts.append(decoded)

        return "\n".join(html_parts), "\n".join(text_parts)

    @staticmethod
    def _parse_html_or_text(
        *,
        html_body: str,
        text_body: str,
        source: str,
        subject: str,
        posted_at: str | None,
    ) -> list[RawJob]:
        jobs: list[RawJob] = []
        seen_urls: set[str] = set()

        if html_body:
            soup = BeautifulSoup(html_body, "html.parser")
            for anchor in soup.find_all("a", href=True):
                href = str(anchor["href"]).strip()
                link_text = re.sub(r"\s+", " ", anchor.get_text(" ", strip=True))
                if not href.startswith("http") or len(link_text) < 4:
                    continue
                if not any(hint in href.lower() for hint in _JOB_LINK_HINTS):
                    continue
                if href in seen_urls or any(
                    skip in link_text.lower()
                    for skip in ("unsubscribe", "view all", "manage alerts", "settings")
                ):
                    continue
                seen_urls.add(href)

                parent_text = (
                    re.sub(r"\s+", " ", anchor.parent.get_text(" | ", strip=True))
                    if anchor.parent
                    else link_text
                )
                company, location = _guess_company_location(
                    parent_text, link_text, fallback_company=source
                )
                jobs.append(
                    RawJob(
                        external_id=href,
                        title=link_text[:180],
                        company=company,
                        location=location,
                        description=f"Email alert ({subject})\n{parent_text}",
                        source=source,
                        job_url=href,
                        apply_url=href,
                        posted_at=posted_at,
                        is_official_source=False,
                    )
                )
        elif text_body:
            for match in re.finditer(r"https?://[^\s<>\"']+", text_body):
                href = match.group(0).rstrip(".,);")
                if not any(hint in href.lower() for hint in _JOB_LINK_HINTS):
                    continue
                if href in seen_urls:
                    continue
                seen_urls.add(href)
                parsed = urlparse(href)
                jobs.append(
                    RawJob(
                        external_id=href,
                        title=subject or f"Job Alert ({parsed.netloc})",
                        company=source.replace("email_", "").title(),
                        description=text_body[:1500],
                        source=source,
                        job_url=href,
                        apply_url=href,
                        posted_at=posted_at,
                        is_official_source=False,
                    )
                )

        return jobs


def _guess_company_location(
    context: str, title: str, *, fallback_company: str
) -> tuple[str, str | None]:
    parts = [p.strip() for p in context.split("|") if p.strip() and p.strip() != title]
    company = parts[0][:100] if parts else fallback_company.replace("email_", "").title()
    location = parts[1][:100] if len(parts) > 1 else None
    return company, location

