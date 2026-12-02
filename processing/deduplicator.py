"""Deduplication engine using source IDs, canonical URLs, req IDs, and content hash."""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from models.job import JobRecord


_OFFICIAL_ATS_SOURCES = {
    "greenhouse",
    "lever",
    "ashby",
    "smartrecruiters",
    "rippling",
    "recruitee",
    "workable",
    "workday",
    "zohorecruit",
    "pyjamahr",
    "darwinbox",
    "custom_html",
    "custom_browser",
}
_TRACKING_QUERY_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "gh_src",
    "lever-source",
    "ref",
    "source",
    "trk",
    "fbclid",
    "gclid",
}
_COMPANY_SUFFIX_RE = re.compile(
    r"\b(?:inc|llc|ltd|pvt|private|limited|corp|corporation|gmbh|plc|co)\b\.?",
    re.IGNORECASE,
)


def canonicalize_url(url: str | None) -> str | None:
    """Normalize URLs by dropping tracking parameters and trailing slashes."""
    if not url:
        return None
    parsed = urlparse(url.strip())
    if not parsed.scheme or not parsed.netloc:
        return None
    filtered_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in _TRACKING_QUERY_PARAMS
    ]
    path = parsed.path.rstrip("/") or "/"
    return urlunparse(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            path,
            "",
            urlencode(sorted(filtered_query)),
            "",
        )
    )


def normalize_company_name(company: str) -> str:
    """Normalize company names for cross-source deduplication."""
    cleaned = _COMPANY_SUFFIX_RE.sub("", company.lower())
    cleaned = re.sub(r"[^a-z0-9\s]", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def normalize_title(title: str) -> str:
    """Normalize job titles conservatively."""
    cleaned = re.sub(r"[^a-z0-9\s+#]", " ", title.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def normalize_location_token(location: str | None) -> str | None:
    """Extract canonical primary city/country token when present."""
    if not location:
        return None
    first_part = location.split("|")[0].split(",")[0].strip().lower()
    if first_part == "bangalore":
        first_part = "bengaluru"
    cleaned = re.sub(r"[^a-z0-9\s]", "", first_part).strip()
    return cleaned or None


def compute_content_hash(job: JobRecord) -> str | None:
    """Compute a content hash only when description is rich enough to avoid collisions."""
    desc = re.sub(r"\s+", " ", (job.description or "").lower()).strip()
    if len(desc) < 120:
        return None
    payload = f"{normalize_company_name(job.company)}|{normalize_title(job.title)}|{desc[:1500]}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


@dataclass
class DeduplicationResult:
    """Summary of deduplicating a batch of normalized jobs."""

    new_jobs: list[JobRecord] = field(default_factory=list)
    duplicates_skipped: int = 0
    official_upgrades: int = 0


class Deduplicator:
    """In-memory deduplication index persisted to seen_jobs.json."""

    def __init__(self, initial_index: dict[str, Any] | None = None) -> None:
        self.records: dict[str, dict[str, Any]] = {}
        self._by_source_ext: dict[str, str] = {}
        self._by_url: dict[str, str] = {}
        self._by_req_id: dict[str, str] = {}
        self._by_content: dict[str, str] = {}
        self._by_cross_source_sig: dict[str, tuple[str, str]] = {}
        self._ext_ids_by_source: dict[str, set[str]] = defaultdict(set)
        self._ext_ids_by_target: dict[str, set[str]] = defaultdict(set)
        self.baselined_targets: set[str] = set()

        if initial_index:
            raw_baselined = initial_index.get("baselined_targets")
            if isinstance(raw_baselined, list):
                self.baselined_targets.update(str(t) for t in raw_baselined if t)
            if isinstance(initial_index.get("records"), dict):
                for job_id, entry in initial_index["records"].items():
                    if isinstance(entry, dict):
                        self._register_entry(job_id, entry)
        self._preexisting_targets: set[str] = set(self.baselined_targets)

    @staticmethod
    def _target_key(source: str, company: str) -> str:
        return f"{source.strip().lower()}:{company.strip().lower()}"

    def get_known_external_ids(
        self, source: str, company: str | None = None
    ) -> set[str]:
        """Return previously indexed external IDs for pre-fetch deduplication."""
        if company:
            return set(self._ext_ids_by_target.get(self._target_key(source, company), set()))
        return set(self._ext_ids_by_source.get(source.strip().lower(), set()))

    def rebuild_from_jobs(self, jobs: list[JobRecord]) -> int:
        """Rebuild missing index entries from persisted jobs.jsonl records."""
        added = 0
        for job in jobs:
            if job.job_id not in self.records:
                self._index_job(job)
                added += 1
        self._preexisting_targets = set(self.baselined_targets)
        return added

    def process_batch(self, jobs: list[JobRecord]) -> DeduplicationResult:
        """Filter out duplicates while preferring official company ATS URLs."""
        result = DeduplicationResult()
        for job in jobs:
            target_key = self._target_key(job.source, job.company)
            matched_id = self._find_duplicate(job)
            if matched_id is None:
                if target_key in self._preexisting_targets:
                    job.is_newly_discovered_id = True
                    if job.posted_at is None:
                        job.date_confidence = "baseline_new_id"
                self.baselined_targets.add(target_key)
                self._index_job(job)
                result.new_jobs.append(job)
                continue

            self.baselined_targets.add(target_key)
            result.duplicates_skipped += 1
            existing = self.records[matched_id]
            existing["last_seen_at"] = job.last_seen_at.isoformat()

            # Prefer official ATS metadata/URLs over aggregator portal records.
            if (
                job.source in _OFFICIAL_ATS_SOURCES
                and existing.get("source") not in _OFFICIAL_ATS_SOURCES
            ):
                existing["source"] = job.source
                existing["external_id"] = job.external_id
                existing["job_url"] = job.job_url
                existing["apply_url"] = job.apply_url
                existing["is_official"] = True
                for url in (
                    canonicalize_url(job.job_url),
                    canonicalize_url(job.apply_url),
                ):
                    if url:
                        self._by_url[url] = matched_id
                self._by_source_ext[f"{job.source}:{job.external_id}"] = matched_id
                result.official_upgrades += 1

        return result

    def export_index(self) -> dict[str, Any]:
        """Serialize in-memory state for atomic persistence in seen_jobs.json."""
        return {
            "records": self.records,
            "baselined_targets": sorted(self.baselined_targets),
        }

    def _find_duplicate(self, job: JobRecord) -> str | None:
        source_ext_key = f"{job.source}:{job.external_id}"
        if source_ext_key in self._by_source_ext:
            return self._by_source_ext[source_ext_key]

        for url in (canonicalize_url(job.job_url), canonicalize_url(job.apply_url)):
            if url and url in self._by_url:
                return self._by_url[url]

        norm_company = normalize_company_name(job.company)
        norm_title = normalize_title(job.title)
        norm_loc = normalize_location_token(job.location) or ""

        if job.requisition_id and norm_loc:
            req_key = (
                f"{norm_company}|{job.requisition_id.strip().lower()}"
                f"|{norm_title}|{norm_loc}"
            )
            if req_key in self._by_req_id:
                return self._by_req_id[req_key]

        content_hash = compute_content_hash(job)
        if content_hash and norm_loc:
            content_key = f"{norm_company}|{norm_title}|{norm_loc}|{content_hash}"
            if content_key in self._by_content:
                return self._by_content[content_key]

        # Conservative cross-source match only (never merge distinct reqs on same ATS).
        if norm_loc:
            sig_key = f"{norm_company}|{norm_title}|{norm_loc}"
            existing = self._by_cross_source_sig.get(sig_key)
            if existing is not None:
                existing_id, existing_source = existing
                if existing_source != job.source:
                    return existing_id

        return None

    def _index_job(self, job: JobRecord) -> None:
        content_hash = compute_content_hash(job)
        entry = {
            "job_id": job.job_id,
            "source": job.source,
            "external_id": job.external_id,
            "company": job.company,
            "title": job.title,
            "location": job.location,
            "requisition_id": job.requisition_id,
            "content_hash": content_hash,
            "job_url": job.job_url,
            "apply_url": job.apply_url,
            "canonical_job_url": canonicalize_url(job.job_url),
            "canonical_apply_url": canonicalize_url(job.apply_url),
            "is_official": job.source in _OFFICIAL_ATS_SOURCES,
            "first_seen_at": job.first_seen_at.isoformat(),
            "last_seen_at": job.last_seen_at.isoformat(),
        }
        self._register_entry(job.job_id, entry)

    def _register_entry(self, job_id: str, entry: dict[str, Any]) -> None:
        self.records[job_id] = entry

        source = str(entry.get("source") or "")
        ext_id = str(entry.get("external_id") or "")
        company = str(entry.get("company") or "")
        if source and ext_id:
            self._by_source_ext[f"{source}:{ext_id}"] = job_id
            self._ext_ids_by_source[source.strip().lower()].add(ext_id)
            if company:
                target_key = self._target_key(source, company)
                self._ext_ids_by_target[target_key].add(ext_id)
                self.baselined_targets.add(target_key)

        for key in ("canonical_job_url", "canonical_apply_url"):
            url = entry.get(key)
            if url:
                self._by_url[str(url)] = job_id

        company = str(entry.get("company") or "")
        title = str(entry.get("title") or "")
        norm_company = normalize_company_name(company)
        norm_title = normalize_title(title)
        norm_loc = normalize_location_token(entry.get("location"))

        req_id = entry.get("requisition_id")
        if norm_company and req_id and norm_loc:
            self._by_req_id[
                f"{norm_company}|{str(req_id).strip().lower()}|{norm_title}|{norm_loc}"
            ] = job_id

        content_hash = entry.get("content_hash")
        if norm_company and norm_title and norm_loc and content_hash:
            self._by_content[
                f"{norm_company}|{norm_title}|{norm_loc}|{content_hash}"
            ] = job_id

        if norm_company and norm_title and norm_loc:
            sig_key = f"{norm_company}|{norm_title}|{norm_loc}"
            self._by_cross_source_sig.setdefault(sig_key, (job_id, source))

