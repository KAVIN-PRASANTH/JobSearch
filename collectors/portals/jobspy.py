"""JobSpy portal collector with per-source limits, Boolean grouping, and recovery."""

from __future__ import annotations

import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from typing import Any, Callable

from bs4 import BeautifulSoup
import httpx
import pandas as pd

from collectors.ats._helpers import _SENIOR_SKIP_PATTERN
from collectors.base import CollectionOutcome
from models.job import RawJob
from models.preferences import JobSpySourceSettings
from processing.normalizer import JobNormalizer


logger = logging.getLogger("job_hunter.collectors.jobspy")


def _clean_value(value: Any) -> Any:
    """Convert Pandas NaN/NaT/None values cleanly to Python None."""
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped else None
    return value


class JobSpyCollector:
    """Collects jobs from permitted portal targets via python-jobspy."""

    def __init__(
        self,
        scrape_fn: Callable[..., pd.DataFrame] | None = None,
        max_workers: int | None = None,
        site_timeout_seconds: float | None = None,
    ) -> None:
        self._scrape_fn = scrape_fn
        self._max_workers = max_workers
        self._site_timeout_seconds = (
            max(10.0, site_timeout_seconds) if site_timeout_seconds is not None else None
        )

    def _get_scrape_fn(self) -> Callable[..., pd.DataFrame]:
        if self._scrape_fn is not None:
            return self._scrape_fn
        from jobspy import scrape_jobs

        return scrape_jobs

    async def collect(
        self,
        settings: JobSpySourceSettings,
        *,
        max_queries: int | None = None,
        recovery_sites: set[str] | None = None,
        known_external_ids: set[str] | None = None,
        rotation_runs: dict[str, int] | None = None,
        query_yields: dict[str, float] | None = None,
    ) -> list[CollectionOutcome]:
        """Run configured JobSpy searches across sites concurrently with per-site timeout."""
        if not settings.enabled or not settings.sites:
            return []

        workers = self._max_workers or max(1, min(settings.max_workers, len(settings.sites)))
        loop = asyncio.get_running_loop()
        executor = ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix="jobspy"
        )

        async def _run_site(site: str) -> CollectionOutcome:
            site_low = site.lower()
            effective_timeout = max(
                10.0,
                float(
                    self._site_timeout_seconds
                    if self._site_timeout_seconds is not None
                    else settings.site_timeout_seconds_per_site.get(
                        site_low, settings.site_timeout_seconds
                    )
                ),
            )
            run_index = (rotation_runs or {}).get(site_low, 0)
            try:
                return await asyncio.wait_for(
                    loop.run_in_executor(
                        executor,
                        self._collect_for_site,
                        site,
                        settings,
                        max_queries,
                        site_low in (recovery_sites or set()),
                        known_external_ids,
                        effective_timeout,
                        run_index,
                        query_yields,
                    ),
                    timeout=effective_timeout,
                )
            except asyncio.TimeoutError:
                logger.warning(
                    "JobSpy site %s exceeded %.0fs budget; cancelling wait cleanly.",
                    site,
                    effective_timeout,
                )
                return CollectionOutcome(
                    source_key=f"jobspy:{site_low}",
                    source_name=f"jobspy_{site_low}",
                    target_name=site_low,
                    error=f"Timed out after {effective_timeout:.0f}s",
                    duration_seconds=effective_timeout,
                )
            except Exception as exc:
                return CollectionOutcome(
                    source_key=f"jobspy:{site_low}",
                    source_name=f"jobspy_{site_low}",
                    target_name=site_low,
                    error=str(exc),
                )

        try:
            return list(await asyncio.gather(*(_run_site(s) for s in settings.sites)))
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    def _build_site_queries(
        self,
        site: str,
        settings: JobSpySourceSettings,
        max_queries: int | None,
        query_yields: dict[str, float] | None = None,
    ) -> list[str]:
        site_low = site.lower()
        use_boolean = (
            site_low in {s.lower() for s in settings.boolean_supported_sites}
            and bool(settings.boolean_query_groups)
        )
        if use_boolean:
            queries = list(settings.boolean_query_groups)
            if settings.run_secondary_queries:
                queries.extend(settings.secondary_boolean_query_groups)
        else:
            queries = list(settings.search_queries or ["AI Engineer"])
            if settings.run_secondary_queries:
                queries.extend(settings.secondary_search_queries)

        if query_yields:
            # Stable priority: known high-yield & untested queries first, 0%-yield later.
            queries.sort(key=lambda q: float(query_yields.get(q, 1.0)), reverse=True)

        if max_queries is not None:
            queries = queries[:max_queries]
        return queries

    def _build_search_plan(
        self,
        site: str,
        settings: JobSpySourceSettings,
        max_queries: int | None,
        query_yields: dict[str, float] | None = None,
    ) -> list[tuple[str, str, bool]]:
        """Build (query, location, is_remote) tuples avoiding redundant pairs."""
        queries = self._build_site_queries(
            site, settings, max_queries, query_yields=query_yields
        )
        locations = list(settings.locations or ["Bengaluru, Karnataka, India"])
        plan: list[tuple[str, str, bool]] = []
        for query in queries:
            for location in locations:
                plan.append((query, location, settings.is_remote))

        if settings.include_remote_india_search and queries:
            limit = max(0, int(settings.remote_query_limit))
            # Add Remote India search without duplicating non-remote city queries.
            for query in queries[: min(limit, len(queries))]:
                plan.append((query, "India", True))

        if settings.include_global_remote_search and queries and settings.global_remote_locations:
            g_limit = max(1, int(settings.global_remote_query_limit))
            for query in queries[: min(g_limit, len(queries))]:
                for g_loc in settings.global_remote_locations:
                    if g_loc and g_loc.strip():
                        plan.append((query, g_loc.strip(), True))
        return plan

    @staticmethod
    def _resolve_country_indeed(location: str, default_country: str) -> str:
        """Select the Indeed country code matching a location (supports worldwide remote)."""
        low = (location or "").strip().lower()
        mapping = (
            (("united states", "usa", "u.s."), "USA"),
            (("united kingdom", "uk", "u.k.", "london"), "UK"),
            (("canada",), "Canada"),
            (("germany", "berlin", "munich"), "Germany"),
            (("netherlands", "amsterdam"), "Netherlands"),
            (("singapore",), "Singapore"),
            (("australia", "sydney", "melbourne"), "Australia"),
            (("ireland", "dublin"), "Ireland"),
            (("uae", "dubai", "united arab emirates"), "UAE"),
            (("india", "bengaluru", "bangalore", "chennai", "coimbatore", "tamil nadu", "madurai", "trichy", "hosur", "salem"), "India"),
        )
        for tokens, country in mapping:
            if any(tok in low for tok in tokens):
                return country
        return default_country

    @staticmethod
    def _rotate_plan_slice(
        plan: list[tuple[str, str, bool]],
        max_per_cycle: int | None,
        run_index: int,
    ) -> list[tuple[str, str, bool]]:
        """Return a rotating slice of plan pairs when per-cycle cap is configured."""
        if not plan or not max_per_cycle or max_per_cycle >= len(plan):
            return plan
        start = (max(0, run_index) * max_per_cycle) % len(plan)
        return [plan[(start + idx) % len(plan)] for idx in range(max_per_cycle)]

    def _collect_for_site(
        self,
        site: str,
        settings: JobSpySourceSettings,
        max_queries: int | None,
        use_recovery_window: bool,
        known_external_ids: set[str] | None,
        site_timeout_seconds: float | None = None,
        run_index: int = 0,
        query_yields: dict[str, float] | None = None,
    ) -> CollectionOutcome:
        started_at = time.perf_counter()
        scrape_fn = self._get_scrape_fn()
        site_low = site.lower()
        source_key = f"jobspy:{site_low}"
        source_name = f"jobspy_{site_low}"
        effective_timeout = max(
            15.0,
            float(
                site_timeout_seconds
                if site_timeout_seconds is not None
                else (
                    self._site_timeout_seconds
                    if self._site_timeout_seconds is not None
                    else settings.site_timeout_seconds
                )
            ),
        )

        results_wanted = settings.results_wanted_per_site.get(
            site_low, settings.results_wanted
        )
        max_pages = max(
            1,
            int(settings.max_pages_per_site.get(site_low, settings.max_pages_per_query)),
        )
        hours_old = (
            settings.recovery_hours_old if use_recovery_window else settings.hours_old
        )

        collected_jobs: list[RawJob] = []
        seen_urls: set[str] = set()
        errors: list[str] = []
        query_stats: list[dict[str, Any]] = []
        consecutive_rate_limits = 0
        total_rate_limits = 0
        http_requests = 0

        full_plan = self._build_search_plan(
            site_low, settings, max_queries, query_yields=query_yields
        )
        plan = self._rotate_plan_slice(
            full_plan,
            settings.max_queries_per_cycle_per_site.get(site_low),
            run_index,
        )
        delay_seconds = float(
            settings.inter_query_delay_seconds_per_site.get(
                site_low, 1.5 if site_low == "linkedin" else 0.75
            )
        )

        stop_loop = False
        for query, location, is_remote_flag in plan:
            if stop_loop or consecutive_rate_limits >= 2 or total_rate_limits >= 2:
                if consecutive_rate_limits >= 2 or total_rate_limits >= 2:
                    logger.warning(
                        "JobSpy stopping remaining %s queries for this cycle after rate-limit signals.",
                        site_low,
                    )
                break
            if (time.perf_counter() - started_at) >= max(15.0, effective_timeout - 25.0):
                logger.info(
                    "JobSpy %s stopping query loop near budget; keeping %d collected jobs.",
                    site_low,
                    len(collected_jobs),
                )
                break

            q_start = time.perf_counter()
            q_jobs = 0
            last_site_err: Any = None
            query_failed = False

            # Skip eager per-card HTML scraping inside LinkedIn; selectively enrich unseen roles below.
            effective_fetch_desc = (
                False if site_low == "linkedin" else settings.fetch_description
            )

            for page_idx in range(max_pages):
                if stop_loop or consecutive_rate_limits >= 2 or total_rate_limits >= 2:
                    break
                if (time.perf_counter() - started_at) >= max(15.0, effective_timeout - 25.0):
                    break

                page_offset = page_idx * results_wanted
                http_requests += 1
                try:
                    kwargs: dict[str, Any] = {
                        "site_name": [site_low],
                        "search_term": query,
                        "location": location,
                        "results_wanted": results_wanted,
                        "hours_old": hours_old,
                        "country_indeed": self._resolve_country_indeed(
                            location, settings.country_indeed
                        ),
                        "job_type": settings.job_type,
                        "is_remote": is_remote_flag,
                        "description_format": "markdown",
                        "fetch_description": effective_fetch_desc,
                        "verbose": 0,
                    }
                    if page_offset > 0:
                        kwargs["offset"] = page_offset
                    if site_low == "google":
                        kwargs["google_search_term"] = f"{query} jobs in {location}"

                    df = scrape_fn(**kwargs)
                    attrs_errors = (getattr(df, "attrs", None) or {}).get("errors") or {}
                    site_err = attrs_errors.get(site_low) if isinstance(attrs_errors, dict) else None
                    if not site_err and isinstance(attrs_errors, dict) and attrs_errors:
                        site_err = next(iter(attrs_errors.values()), None)
                    last_site_err = site_err

                    raw_rows = 0 if df is None else len(df)
                    new_on_page = 0
                    if df is not None and not df.empty:
                        parsed = self._dataframe_to_raw_jobs(
                            df,
                            site_low,
                            search_query=query,
                            known_external_ids=known_external_ids,
                        )
                        new_on_page = len(parsed)
                        for rj in parsed:
                            if rj.job_url not in seen_urls:
                                seen_urls.add(rj.job_url)
                                collected_jobs.append(rj)
                                q_jobs += 1

                    if site_err:
                        err_str = str(site_err)
                        errors.append(f"{site_low} ({query} @ {location}): {err_str}")
                        if any(
                            code in err_str.lower()
                            for code in ("429", "406", "403", "recaptcha", "blocked", "too many requests")
                        ):
                            consecutive_rate_limits += 1
                            total_rate_limits += 1
                            if (
                                self._scrape_fn is None
                                and consecutive_rate_limits < 2
                                and total_rate_limits < 2
                            ):
                                time.sleep(max(delay_seconds * 2.0, 5.0))
                            break
                    else:
                        consecutive_rate_limits = 0

                    if self._scrape_fn is None and delay_seconds > 0:
                        time.sleep(delay_seconds)

                    # Early-stop deeper pagination when reaching end of results or mostly already-seen jobs.
                    if raw_rows < results_wanted:
                        break
                    if (
                        known_external_ids
                        and raw_rows > 0
                        and new_on_page < max(3, int(raw_rows * 0.2))
                    ):
                        break
                except Exception as exc:
                    query_failed = True
                    err_str = str(exc)
                    if "interpreter shutdown" in err_str.lower():
                        stop_loop = True
                        break
                    msg = f"{site_low} ({query} @ {location}): {err_str}"
                    logger.warning("JobSpy query failed: %s", msg)
                    errors.append(msg)
                    last_site_err = err_str
                    if any(
                        code in err_str.lower()
                        for code in ("429", "406", "403", "recaptcha", "blocked", "too many requests")
                    ):
                        consecutive_rate_limits += 1
                        total_rate_limits += 1
                        if (
                            self._scrape_fn is None
                            and consecutive_rate_limits < 2
                            and total_rate_limits < 2
                        ):
                            time.sleep(max(delay_seconds * 2.0, 5.0))
                    break

            query_stats.append(
                {
                    "site": site_low,
                    "query": query,
                    "location": location,
                    "remote": is_remote_flag,
                    "raw_jobs": q_jobs,
                    "duration_seconds": round(time.perf_counter() - q_start, 2),
                    "error": str(last_site_err)[:160] if (last_site_err or query_failed) else None,
                }
            )

        if (
            self._scrape_fn is None
            and site_low == "linkedin"
            and settings.fetch_description
            and collected_jobs
            and (time.perf_counter() - started_at) < effective_timeout - 15.0
        ):
            http_requests += self._enrich_linkedin_descriptions(
                collected_jobs,
                max_fetches=max(1, settings.linkedin_detail_max_fetches),
            )
            # Defer un-enriched LinkedIn cards so seen_jobs.json never caches empty shells
            collected_jobs = [j for j in collected_jobs if (j.description or "").strip()]

        duration = round(time.perf_counter() - started_at, 2)
        if not collected_jobs and errors:
            return CollectionOutcome(
                source_key=source_key,
                source_name=source_name,
                target_name=site_low,
                error="; ".join(errors[:3]),
                http_requests=http_requests,
                duration_seconds=duration,
                query_stats=query_stats,
            )

        return CollectionOutcome(
            source_key=source_key,
            source_name=source_name,
            target_name=site_low,
            jobs=collected_jobs,
            http_requests=http_requests,
            duration_seconds=duration,
            query_stats=query_stats,
        )

    @staticmethod
    def _enrich_linkedin_descriptions(
        jobs: list[RawJob], max_fetches: int = 10, detail_delay: float = 0.8
    ) -> int:
        """Selectively fetch LinkedIn guest job descriptions only for unseen non-senior roles."""
        fetched = 0
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
            )
        }
        with httpx.Client(timeout=5.0, follow_redirects=True, headers=headers) as client:
            for job in jobs:
                if fetched >= max_fetches:
                    break
                if job.description and len(job.description.strip()) > 40:
                    continue
                if _SENIOR_SKIP_PATTERN.search(job.title or ""):
                    continue
                raw_id = job.external_id.removeprefix("li-").strip()
                if not raw_id.isdigit():
                    continue
                fetched += 1
                try:
                    resp = client.get(
                        f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{raw_id}"
                    )
                    if resp.status_code in (403, 429):
                        break
                    if resp.status_code == 200 and resp.text:
                        soup = BeautifulSoup(resp.text, "html.parser")
                        desc_el = soup.select_one(
                            ".show-more-less-html__markup, .description__text"
                        )
                        if desc_el:
                            job.description = desc_el.get_text(" ", strip=True)
                    if detail_delay > 0:
                        time.sleep(detail_delay)
                except Exception:
                    continue
        return fetched

    @staticmethod
    def _dataframe_to_raw_jobs(
        df: pd.DataFrame,
        default_site: str,
        *,
        search_query: str | None = None,
        known_external_ids: set[str] | None = None,
    ) -> list[RawJob]:
        jobs: list[RawJob] = []
        for row in df.to_dict(orient="records"):
            title = _clean_value(row.get("title"))
            company = _clean_value(row.get("company"))
            job_url = _clean_value(row.get("job_url"))
            if not title or not company or not job_url:
                continue

            site = _clean_value(row.get("site")) or default_site
            source_name = f"jobspy_{str(site).lower()}"
            external_id = str(_clean_value(row.get("id")) or job_url)
            if known_external_ids and f"{source_name}:{external_id}" in known_external_ids:
                # Still emit lightweight entry? Skip completely to avoid downstream work?
                # Keep light record only if needed; skipping repeated already-seen rows avoids redundant work.
                continue

            apply_url = _clean_value(row.get("job_url_direct")) or job_url

            is_remote = _clean_value(row.get("is_remote"))
            work_mode = "Remote" if is_remote is True else None

            raw_date = _clean_value(row.get("date_posted"))
            posted_at: str | datetime | None = None
            if isinstance(raw_date, datetime):
                posted_at = raw_date
            elif isinstance(raw_date, date):
                posted_at = raw_date.isoformat()
            elif raw_date is not None:
                posted_at = str(raw_date)

            salary = JobSpyCollector._build_salary(row)
            raw_exp = _clean_value(row.get("experience_range")) or _clean_value(
                row.get("experience")
            )
            exp_text = f"Experience: {raw_exp}" if raw_exp is not None else ""
            exp_min, exp_max, _, _ = JobNormalizer.extract_experience_details(
                exp_text, job_url=str(job_url)
            )

            jobs.append(
                RawJob(
                    external_id=external_id,
                    title=str(title),
                    company=str(company),
                    location=_clean_value(row.get("location")),
                    work_mode=work_mode,
                    employment_type=_clean_value(row.get("job_type")),
                    description=str(_clean_value(row.get("description")) or ""),
                    salary=salary,
                    experience_min=float(exp_min) if exp_min is not None else None,
                    experience_max=float(exp_max) if exp_max is not None else None,
                    source=source_name,
                    job_url=str(job_url),
                    apply_url=str(apply_url),
                    posted_at=posted_at,
                    search_query=search_query,
                    is_official_source=False,
                )
            )
        return jobs

    @staticmethod
    def _build_salary(row: dict[str, Any]) -> dict[str, Any] | None:
        min_amt = _clean_value(row.get("min_amount"))
        max_amt = _clean_value(row.get("max_amount"))
        currency = _clean_value(row.get("currency"))
        interval = _clean_value(row.get("interval"))
        if min_amt is None and max_amt is None:
            return None
        return {
            "min": min_amt,
            "max": max_amt,
            "currency": currency,
            "interval": interval,
        }
