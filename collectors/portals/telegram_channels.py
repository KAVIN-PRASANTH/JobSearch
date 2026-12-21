"""Public recruitment Telegram web channel preview collector (t.me/s/...)."""

from __future__ import annotations

import logging
import re
import time
from typing import Iterable

import httpx
from bs4 import BeautifulSoup

from collectors.base import CollectionOutcome
from core.rate_limiter import DomainRateLimiter
from core.retry_handler import fetch_text_with_retry
from models.job import RawJob


logger = logging.getLogger("job_hunter.collectors.telegram")

_ROLE_LINE_RE = re.compile(
    r"(?:role|position|job\s*title|opening|profile)\s*[:\-]\s*(.+)", re.IGNORECASE
)
_COMPANY_LINE_RE = re.compile(
    r"(?:company|organization|org)\s*[:\-]\s*(.+)", re.IGNORECASE
)
_HIRING_HEADLINE_RE = re.compile(
    r"^\s*(?P<company>[A-Za-z0-9.&'()\s-]{2,45}?)\s+is\s+hiring(?:\s+(?:for|a|an))?\s+(?P<role>.+)$",
    re.IGNORECASE,
)
_LOCATION_LINE_RE = re.compile(
    r"(?:location|city|place)\s*[:\-]\s*(.+)", re.IGNORECASE
)
_JOB_SIGNAL_RE = re.compile(
    r"\b(?:hiring|engineer|developer|software|python|ai|ml|llm|apply|off[- ]?campus|sde|graduate)\b",
    re.IGNORECASE,
)
_PROMO_LINE_RE = re.compile(
    r"(?:whatsapp\s+group|join\s+(?:now|our|for\s+more)|telegram\s+channel|subscribe\s+now)",
    re.IGNORECASE,
)
_ALPHA_RE = re.compile(r"[A-Za-z]{2,}")


def _clean_line(line: str) -> str:
    return re.sub(r"^[^\w@#]+", "", line).strip()


class TelegramChannelsCollector:
    """Collects public job postings from configured t.me/telegram.me preview pages."""

    source_name = "telegram"
    BASE_URL = "https://t.me/s/{channel}"
    FALLBACK_URLS: tuple[str, ...] = ("https://telegram.me/s/{channel}",)

    def __init__(self) -> None:
        self._prefer_fallback = False

    async def collect(
        self,
        channels: Iterable[str],
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None = None,
    ) -> list[CollectionOutcome]:
        outcomes: list[CollectionOutcome] = []
        for raw_channel in channels:
            channel = raw_channel.strip().lstrip("@")
            if not channel:
                continue
            outcomes.append(await self._collect_channel(channel, client, rate_limiter))
        return outcomes

    async def _collect_channel(
        self,
        channel: str,
        client: httpx.AsyncClient,
        rate_limiter: DomainRateLimiter | None,
    ) -> CollectionOutcome:
        started = time.monotonic()
        source_key = f"telegram:{channel}"
        templates = (
            [*self.FALLBACK_URLS, self.BASE_URL]
            if self._prefer_fallback
            else [self.BASE_URL, *self.FALLBACK_URLS]
        )
        http_requests = 0
        last_exc: Exception | None = None
        for idx, tmpl in enumerate(templates):
            url = tmpl.format(channel=channel)
            http_requests += 1
            try:
                html_text, _ = await fetch_text_with_retry(
                    client,
                    url,
                    rate_limiter=rate_limiter,
                    max_attempts=1 if idx < len(templates) - 1 else 2,
                )
                if idx > 0 and "telegram.me" in url:
                    self._prefer_fallback = True
                jobs = self._parse_channel_html(html_text, channel)
                return CollectionOutcome(
                    source_key=source_key,
                    source_name=self.source_name,
                    target_name=f"@{channel}",
                    jobs=jobs,
                    http_requests=http_requests,
                    duration_seconds=round(time.monotonic() - started, 3),
                )
            except Exception as exc:
                last_exc = exc

        logger.warning("Telegram channel collection failed for @%s: %s", channel, last_exc)
        return CollectionOutcome(
            source_key=source_key,
            source_name=self.source_name,
            target_name=f"@{channel}",
            error=str(last_exc),
            http_requests=max(1, http_requests),
            duration_seconds=round(time.monotonic() - started, 3),
        )

    def _parse_channel_html(self, html_text: str, channel: str) -> list[RawJob]:
        soup = BeautifulSoup(html_text, "html.parser")
        results: list[RawJob] = []

        for msg in soup.select(".tgme_widget_message"):
            post_id = str(msg.get("data-post") or "").strip()
            text_el = msg.select_one(".tgme_widget_message_text")
            if not text_el:
                continue
            raw_text = text_el.get_text("\n", strip=True)
            if not raw_text or not _JOB_SIGNAL_RE.search(raw_text):
                continue

            time_el = msg.select_one("time[datetime]")
            posted_at = str(time_el["datetime"]) if time_el else None

            external_links: list[str] = []
            for a in text_el.find_all("a", href=True):
                href = str(a["href"]).strip()
                low = href.lower()
                if (
                    href.startswith("http")
                    and "t.me/" not in low
                    and "telegram.me/" not in low
                    and "whatsapp.com" not in low
                    and "chat.whatsapp" not in low
                ):
                    external_links.append(href)

            if not external_links:
                continue

            apply_url = external_links[0]
            title = ""
            company = ""
            location = "India"
            meaningful_lines: list[str] = []

            for raw_line in raw_text.splitlines():
                cleaned = _clean_line(raw_line)
                if not cleaned or not _ALPHA_RE.search(cleaned) or _PROMO_LINE_RE.search(cleaned):
                    continue
                meaningful_lines.append(cleaned)
                if not title and (m := _ROLE_LINE_RE.search(cleaned)):
                    title = m.group(1).strip()
                elif not company and (m := _COMPANY_LINE_RE.search(cleaned)):
                    company = m.group(1).strip()
                elif (m := _LOCATION_LINE_RE.search(cleaned)):
                    location = m.group(1).strip()
                elif not title and (m := _HIRING_HEADLINE_RE.match(cleaned)):
                    company = company or m.group("company").strip()
                    title = m.group("role").strip()

            if not title and meaningful_lines:
                title = meaningful_lines[0][:120]
            if not title or not _ALPHA_RE.search(title) or _PROMO_LINE_RE.search(title):
                continue
            if not company:
                company = f"Telegram @{channel}"

            results.append(
                RawJob(
                    external_id=post_id or apply_url,
                    title=title,
                    company=company,
                    location=location,
                    employment_type="Full-time",
                    description=raw_text,
                    source=self.source_name,
                    job_url=apply_url,
                    apply_url=apply_url,
                    posted_at=posted_at,
                    is_official_source=False,
                )
            )
        return results
