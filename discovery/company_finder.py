"""Orchestrates discovering, verifying, and saving new company ATS configurations."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from urllib.parse import urlparse

import httpx

from discovery.ats_detector import ATSDetectionResult, ATSDetector
from discovery.career_page_finder import CareerPageFinder
from discovery.directory_sources import CompanySeed
from discovery.endpoint_validator import EndpointValidator
from models.company import CompanyConfig
from storage.file_manager import FileManager


logger = logging.getLogger("job_hunter.discovery.company_finder")

_AMBIGUOUS_SLUGS = {
    "app",
    "api",
    "ai",
    "chat",
    "cloud",
    "data",
    "dev",
    "edge",
    "go",
    "home",
    "india",
    "io",
    "jobs",
    "labs",
    "live",
    "mail",
    "news",
    "pay",
    "pro",
    "shop",
    "tech",
    "use",
    "web",
    "work",
}

_PROBE_ATS_PLATFORMS = (
    "greenhouse",
    "lever",
    "ashby",
    "smartrecruiters",
    "workable",
    "recruitee",
    "rippling",
)


def _normalize_host(url: str) -> str:
    host = urlparse(url.strip()).netloc.lower()
    return host.removeprefix("www.")


def _derive_candidate_slugs(company_name: str, website_url: str) -> list[str]:
    """Generate clean unique slug candidates from company name and root domain."""
    host = _normalize_host(website_url)
    domain_root = host.split(".")[0] if host else ""
    clean_name = re.sub(r"[^a-zA-Z0-9]+", "", company_name.lower())
    hyphen_name = re.sub(r"[^a-zA-Z0-9]+", "-", company_name.lower()).strip("-")

    candidates: list[str] = []
    for raw in (domain_root, domain_root.replace("-", ""), clean_name, hyphen_name):
        slug = raw.strip("-_.")
        if (
            slug
            and len(slug) >= 4
            and slug not in _AMBIGUOUS_SLUGS
            and slug not in candidates
        ):
            candidates.append(slug)
    return candidates[:3]


class CompanyFinder:
    """Discovers ATS endpoints concurrently from seeds and saves verified companies."""

    def __init__(
        self,
        *,
        career_finder: CareerPageFinder | None = None,
        ats_detector: ATSDetector | None = None,
        validator: EndpointValidator | None = None,
        file_manager: FileManager | None = None,
        max_concurrency: int = 12,
    ) -> None:
        self.career_finder = career_finder or CareerPageFinder()
        self.ats_detector = ats_detector or ATSDetector()
        self.validator = validator or EndpointValidator()
        self.file_manager = file_manager or FileManager()
        self.max_concurrency = max(1, max_concurrency)

    async def discover_and_update(
        self,
        *,
        seed_urls: list[str] | None = None,
        candidates: list[CompanySeed] | None = None,
        companies_file: Path,
        client: httpx.AsyncClient,
        max_companies: int = 100,
    ) -> list[CompanyConfig]:
        """Discover ATS boards for seeds concurrently and append newly verified companies."""
        existing = self._load_existing(companies_file)
        existing_keys = {(c.ats, c.board_token.lower()) for c in existing}
        existing_hosts = {
            _normalize_host(c.website) for c in existing if c.website
        }
        existing_names = {c.company.strip().lower() for c in existing}

        work_items: list[CompanySeed] = list(candidates or [])
        for raw_url in seed_urls or []:
            norm_url = raw_url.strip().rstrip("/")
            if not norm_url:
                continue
            work_items.append(
                CompanySeed(
                    name=self.ats_detector.infer_company_name(norm_url),
                    website=norm_url,
                    priority="medium",
                )
            )

        filtered_items: list[CompanySeed] = []
        queued_hosts: set[str] = set()
        for item in work_items:
            host = _normalize_host(item.website)
            if (
                not host
                or host in existing_hosts
                or host in queued_hosts
                or item.name.strip().lower() in existing_names
            ):
                continue
            queued_hosts.add(host)
            filtered_items.append(item)
            if len(filtered_items) >= max_companies:
                break

        if not filtered_items:
            return []

        sem = asyncio.Semaphore(self.max_concurrency)
        lock = asyncio.Lock()
        newly_verified: list[CompanyConfig] = []

        async def _process_one(seed: CompanySeed) -> None:
            norm_url = seed.website.strip().rstrip("/")
            host = _normalize_host(norm_url)
            async with sem:
                career_url, html_text = await self._safe_find_career_page(
                    norm_url, client
                )
                if career_url:
                    detected = await self.ats_detector.detect(career_url, html_text)
                    if detected is not None:
                        key = (detected.ats, detected.board_token.lower())
                        async with lock:
                            already_known = key in existing_keys
                        if not already_known:
                            ok, config, job_count = await self.validator.validate(
                                company_name=seed.name,
                                website=norm_url,
                                candidate=detected,
                                client=client,
                                default_priority=seed.priority,
                            )
                            if ok and config is not None:
                                async with lock:
                                    if key not in existing_keys and host not in existing_hosts:
                                        existing.append(config)
                                        existing_keys.add(key)
                                        existing_hosts.add(host)
                                        newly_verified.append(config)
                                        logger.info(
                                            "Discovered & verified %s on %s (%s, %d jobs)",
                                            config.company,
                                            config.ats,
                                            config.board_token,
                                            job_count,
                                        )
                                return

                # Slug probe fallback across public JSON ATS endpoints concurrently.
                slugs = _derive_candidate_slugs(seed.name, norm_url)
                if not slugs:
                    return

                probe_url = career_url or norm_url
                probe_platforms = list(_PROBE_ATS_PLATFORMS)
                if seed.priority == "high" or host.endswith(".in"):
                    probe_platforms.extend(["darwinbox", "pyjamahr"])
                for slug in slugs:
                    probe_tasks = []
                    for ats_name in probe_platforms:
                        key = (ats_name, slug.lower())
                        async with lock:
                            already_known = key in existing_keys or host in existing_hosts
                        if already_known:
                            continue
                        candidate = ATSDetectionResult(
                            ats=ats_name,  # type: ignore[arg-type]
                            board_token=slug,
                            career_url=probe_url,
                            detected_by="slug_probe",
                        )
                        probe_tasks.append(
                            self.validator.validate(
                                company_name=seed.name,
                                website=norm_url,
                                candidate=candidate,
                                client=client,
                                default_priority=seed.priority,
                            )
                        )
                    if not probe_tasks:
                        continue
                    outcomes = await asyncio.gather(*probe_tasks)
                    for ok, config, job_count in outcomes:
                        if ok and config is not None and job_count > 0:
                            key = (config.ats, config.board_token.lower())
                            async with lock:
                                if key not in existing_keys and host not in existing_hosts:
                                    existing.append(config)
                                    existing_keys.add(key)
                                    existing_hosts.add(host)
                                    newly_verified.append(config)
                                    logger.info(
                                        "Discovered & verified %s on %s (%s, %d jobs)",
                                        config.company,
                                        config.ats,
                                        config.board_token,
                                        job_count,
                                    )
                            return

        await asyncio.gather(*(_process_one(seed) for seed in filtered_items))

        if newly_verified:
            await self.file_manager.write_json_atomic(
                companies_file,
                [c.model_dump(mode="json", exclude_none=True) for c in existing],
            )

        return newly_verified

    async def _safe_find_career_page(
        self, website_url: str, client: httpx.AsyncClient
    ) -> tuple[str | None, str | None]:
        try:
            return await asyncio.wait_for(
                self.career_finder.find_career_page(website_url, client),
                timeout=12.0,
            )
        except Exception:
            return None, None

    @staticmethod
    def _load_existing(companies_file: Path) -> list[CompanyConfig]:
        if not companies_file.exists():
            return []
        try:
            raw = json.loads(companies_file.read_text(encoding="utf-8"))
            if not isinstance(raw, list):
                return []
            return [CompanyConfig.model_validate(item) for item in raw]
        except Exception:
            return []
