"""Shared XML/HTML utilities for RSS/Atom aggregator collectors."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Iterable

from bs4 import BeautifulSoup


def strip_html(raw: str | None) -> str:
    """Convert HTML fragment to compact plain text."""
    if not raw:
        return ""
    return BeautifulSoup(raw, "html.parser").get_text(" ", strip=True)


def split_company_title(raw_title: str, default_company: str = "Unknown") -> tuple[str, str]:
    """Split 'Company: Job Title' style feed headings cleanly."""
    cleaned = " ".join(raw_title.split())
    if ":" in cleaned:
        left, right = cleaned.split(":", 1)
        if left.strip() and right.strip():
            return left.strip(), right.strip()
    if " - " in cleaned:
        left, right = cleaned.split(" - ", 1)
        if left.strip() and right.strip():
            return left.strip(), right.strip()
    return default_company, cleaned


def safe_find_text(element: ET.Element, tag_names: Iterable[str], namespaces: dict[str, str] | None = None) -> str:
    """Return stripped text of the first matching child tag."""
    for tag in tag_names:
        val = element.findtext(tag, default="", namespaces=namespaces)
        if val and val.strip():
            return val.strip()
    return ""

