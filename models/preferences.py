"""Search preferences, AI weights, source settings, and filter decision schemas."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ScoringWeights(BaseModel):
    """Configurable AI job matching weights normalized to 100% (Section 8)."""

    technical_skills: int = 40
    experience: int = 25
    role_relevance: int = 20
    location: int = 10
    education: int = 5

    def normalized(self) -> dict[str, float]:
        """Return weights normalized so they sum to 1.0."""
        raw = {
            "technical_skills": max(0, self.technical_skills),
            "experience": max(0, self.experience),
            "role_relevance": max(0, self.role_relevance),
            "location": max(0, self.location),
            "education": max(0, self.education),
        }
        total = sum(raw.values()) or 100
        return {k: v / total for k, v in raw.items()}


class SearchPreferences(BaseModel):
    """Candidate job search preferences for rule-based filtering & AI ranking."""

    experience_min_years: float = 0
    experience_max_years: float = 3
    preferred_experience_max_years: float = 2
    primary_locations: list[str] = Field(default_factory=list)
    additional_locations: list[str] = Field(default_factory=list)
    accept_global_remote: bool = False
    employment_types: list[str] = Field(default_factory=lambda: ["Full-time"])
    expected_salary_lpa_min: float | None = 12
    expected_salary_lpa_max: float | None = 18
    primary_language: str = "Python"
    freshness_hours: int = 24
    freshness_hours_career_pages: int = 72
    enforce_freshness: bool = True
    require_posted_at_for_portals: bool = True
    require_posted_at_for_career_pages: bool = True
    keep_unspecified_experience: bool = True
    keep_unspecified_salary: bool = True
    keep_unspecified_location: bool = False
    target_roles: list[str] = Field(default_factory=list)
    excluded_title_keywords: list[str] = Field(default_factory=list)
    scoring_weights: ScoringWeights = Field(default_factory=ScoringWeights)
    instant_alert_min_score: int = 80
    daily_summary_min_score: int = 65
    daily_summary_hour_ist: int = 20


class ATSSourceSettings(BaseModel):
    """Settings for ATS board collectors."""

    enabled: bool = True
    platforms: list[str] = Field(
        default_factory=lambda: [
            "greenhouse",
            "lever",
            "ashby",
            "smartrecruiters",
            "recruitee",
            "workable",
            "workday",
            "dover",
            "teamtailor",
            "custom",
        ]
    )
    requests_per_second_per_domain: float = 2.0
    max_concurrent_requests: int = 15
    save_raw_payloads: bool = False
    smartrecruiters_fetch_details: bool = False
    smartrecruiters_detail_locations: list[str] = Field(
        default_factory=lambda: ["bengaluru", "bangalore", "chennai", "coimbatore", "india"]
    )


class JobSpySourceSettings(BaseModel):
    """Settings for JobSpy portal collector with per-source limits and Boolean grouping."""

    enabled: bool = True
    sites: list[str] = Field(
        default_factory=lambda: ["indeed", "linkedin", "naukri", "glassdoor"]
    )
    search_queries: list[str] = Field(default_factory=list)
    secondary_search_queries: list[str] = Field(default_factory=list)
    boolean_query_groups: list[str] = Field(default_factory=list)
    secondary_boolean_query_groups: list[str] = Field(default_factory=list)
    boolean_supported_sites: list[str] = Field(
        default_factory=lambda: ["indeed", "glassdoor", "linkedin"]
    )
    locations: list[str] = Field(default_factory=list)
    include_remote_india_search: bool = True
    remote_query_limit: int = 2
    include_global_remote_search: bool = False
    global_remote_locations: list[str] = Field(
        default_factory=lambda: [
            "United States",
            "United Kingdom",
            "Canada",
            "Germany",
            "Netherlands",
            "Singapore",
            "Australia",
        ]
    )
    global_remote_query_limit: int = 3
    country_indeed: str = "India"
    results_wanted: int = 30
    results_wanted_per_site: dict[str, int] = Field(
        default_factory=lambda: {
            "indeed": 30,
            "glassdoor": 30,
            "naukri": 25,
            "linkedin": 25,
        }
    )
    max_pages_per_query: int = 1
    max_pages_per_site: dict[str, int] = Field(default_factory=dict)
    site_timeout_seconds: float = 120.0
    site_timeout_seconds_per_site: dict[str, float] = Field(default_factory=dict)
    max_queries_per_cycle_per_site: dict[str, int] = Field(default_factory=dict)
    inter_query_delay_seconds_per_site: dict[str, float] = Field(default_factory=dict)
    linkedin_detail_max_fetches: int = 10
    hours_old: int = 24
    recovery_hours_old: int = 36
    job_type: str = "fulltime"
    is_remote: bool = False
    fetch_description: bool = True
    max_workers: int = 4
    run_secondary_queries: bool = True


class AggregatorsSourceSettings(BaseModel):
    """Settings for free/optional job aggregator APIs, feeds, and challenges."""

    enabled: bool = True
    remoteok_enabled: bool = True
    jobicy_enabled: bool = True
    remotive_enabled: bool = True
    himalayas_enabled: bool = True
    weworkremotely_enabled: bool = True
    workingnomads_enabled: bool = True
    hasjob_enabled: bool = True
    hn_hiring_enabled: bool = True
    python_org_enabled: bool = True
    unstop_enabled: bool = True
    hackerearth_enabled: bool = True
    hackerrank_enabled: bool = True
    telegram_channels_enabled: bool = True
    telegram_channels: list[str] = Field(
        default_factory=lambda: [
            "jobs_and_internships_updates",
            "fresheroffcampus",
        ]
    )
    adzuna_enabled: bool = True
    jooble_enabled: bool = True
    search_queries: list[str] = Field(
        default_factory=lambda: ["AI Engineer", "Python Developer", "GenAI Engineer"]
    )
    adzuna_country: str = "in"
    adzuna_countries: list[str] = Field(default_factory=list)
    jooble_location: str = "Bengaluru"


class EmailAlertsSettings(BaseModel):
    """Settings for official job alert IMAP collection."""

    enabled: bool = False
    max_emails_per_run: int = 30
    unread_only: bool = False
    allowed_senders: list[str] = Field(
        default_factory=lambda: [
            "linkedin.com",
            "naukri.com",
            "wellfound.com",
            "angel.co",
            "foundit.in",
            "monsterindia.com",
            "cutshort.io",
        ]
    )


class SchedulerSettings(BaseModel):
    """Intervals (in seconds) for continuous background monitoring."""

    high_priority_interval_seconds: int = 300
    standard_interval_seconds: int = 900
    fast_feeds_interval_seconds: int = 180
    email_alerts_interval_seconds: int = 300
    portals_interval_seconds: int = 1800
    discovery_interval_seconds: int = 86400
    closed_check_interval_seconds: int = 86400
    backup_interval_seconds: int = 86400
    adaptive_scheduling: bool = True
    min_adaptive_interval_seconds: int = 180
    max_adaptive_interval_seconds: int = 2700


class DiscoverySettings(BaseModel):
    """Seed domains and public directory settings for automated company ATS discovery."""

    enabled: bool = True
    use_yc_oss_directory: bool = True
    seed_urls: list[str] = Field(default_factory=list)
    max_companies_per_run: int = 100


class WhatsAppSettings(BaseModel):
    """Notification behavior for WhatsApp alerts."""

    enabled: bool = True
    include_daily_summary: bool = True
    max_instant_alerts_per_cycle: int = 10


class SourcesConfig(BaseModel):
    """Combined collector, scheduler, discovery, and notification configuration."""

    ats: ATSSourceSettings = Field(default_factory=ATSSourceSettings)
    jobspy: JobSpySourceSettings = Field(default_factory=JobSpySourceSettings)
    aggregators: AggregatorsSourceSettings = Field(
        default_factory=AggregatorsSourceSettings
    )
    email_alerts: EmailAlertsSettings = Field(default_factory=EmailAlertsSettings)
    scheduler: SchedulerSettings = Field(default_factory=SchedulerSettings)
    discovery: DiscoverySettings = Field(default_factory=DiscoverySettings)
    whatsapp: WhatsAppSettings = Field(default_factory=WhatsAppSettings)


class FilterDecision(BaseModel):
    """Deterministic explanation of rule filter outcome."""

    passed: bool
    reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    rejected_by: str | None = None
