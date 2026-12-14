"""Application settings and filesystem paths."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Central settings loaded from environment variables and defaults."""

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Job Hunter"
    version: str = "1.0.0"

    log_level: str = Field(default="INFO", alias="JOB_HUNTER_LOG_LEVEL")
    timezone: str = Field(default="Asia/Kolkata", alias="JOB_HUNTER_TIMEZONE")
    max_concurrent_requests: int = Field(
        default=15, alias="JOB_HUNTER_MAX_CONCURRENT_REQUESTS"
    )
    request_timeout_seconds: float = Field(
        default=20.0, alias="JOB_HUNTER_REQUEST_TIMEOUT_SECONDS"
    )

    # Dashboard
    dashboard_host: str = Field(default="127.0.0.1", alias="DASHBOARD_HOST")
    dashboard_port: int = Field(default=8000, alias="DASHBOARD_PORT")

    # NVIDIA AI API
    nvidia_api_key: str | None = Field(default=None, alias="NVIDIA_API_KEY")
    nvidia_base_url: str = Field(
        default="https://integrate.api.nvidia.com/v1", alias="NVIDIA_BASE_URL"
    )
    nvidia_model: str = Field(
        default="nvidia/nemotron-3.5-super-vl-120b-a12b", alias="NVIDIA_MODEL"
    )
    nvidia_fallback_model: str | None = Field(
        default="nvidia/nemotron-3-ultra-550b-a55b", alias="NVIDIA_FALLBACK_MODEL"
    )
    nvidia_fallback_models: list[str] = Field(
        default_factory=lambda: [
            "nvidia/nemotron-3-ultra-550b-a55b",
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
            "poolside/laguna-xs-2.1",
            "minimaxai/minimax-m3.1-flash",
        ]
    )
    nvidia_reasoning_effort: str | None = Field(
        default=None, alias="NVIDIA_REASONING_EFFORT"
    )

    # WhatsApp Notifications
    whatsapp_enabled: bool = Field(default=True, alias="WHATSAPP_ENABLED")
    whatsapp_provider: str = Field(default="meta", alias="WHATSAPP_PROVIDER")
    whatsapp_recipient_number: str | None = Field(
        default=None, alias="WHATSAPP_RECIPIENT_NUMBER"
    )
    whatsapp_access_token: str | None = Field(
        default=None, alias="WHATSAPP_ACCESS_TOKEN"
    )
    whatsapp_phone_number_id: str | None = Field(
        default=None, alias="WHATSAPP_PHONE_NUMBER_ID"
    )
    whatsapp_api_version: str = Field(default="v21.0", alias="WHATSAPP_API_VERSION")
    whatsapp_webhook_verify_token: str = Field(
        default="job-hunter-verify-token", alias="WHATSAPP_WEBHOOK_VERIFY_TOKEN"
    )
    twilio_account_sid: str | None = Field(default=None, alias="TWILIO_ACCOUNT_SID")
    twilio_auth_token: str | None = Field(default=None, alias="TWILIO_AUTH_TOKEN")
    twilio_whatsapp_from: str | None = Field(
        default=None, alias="TWILIO_WHATSAPP_FROM"
    )

    # Official Email Alerts (IMAP)
    email_alerts_enabled: bool = Field(default=False, alias="EMAIL_ALERTS_ENABLED")
    imap_host: str = Field(default="imap.gmail.com", alias="IMAP_HOST")
    imap_port: int = Field(default=993, alias="IMAP_PORT")
    imap_user: str | None = Field(default=None, alias="IMAP_USER")
    imap_password: str | None = Field(default=None, alias="IMAP_PASSWORD")
    imap_folder: str = Field(default="INBOX", alias="IMAP_FOLDER")

    # Optional Aggregator APIs
    adzuna_app_id: str | None = Field(default=None, alias="ADZUNA_APP_ID")
    adzuna_app_key: str | None = Field(default=None, alias="ADZUNA_APP_KEY")
    jooble_api_key: str | None = Field(default=None, alias="JOOBLE_API_KEY")

    # Paths
    base_dir: Path = BASE_DIR
    config_dir: Path = BASE_DIR / "config"
    data_dir: Path = BASE_DIR / "data"
    raw_data_dir: Path = BASE_DIR / "data" / "raw"
    logs_dir: Path = BASE_DIR / "logs"
    backups_dir: Path = BASE_DIR / "backups"
    resumes_dir: Path = BASE_DIR / "resumes"
    frontend_dist_dir: Path = BASE_DIR / "frontend" / "dist"

    companies_file: Path = BASE_DIR / "config" / "companies.json"
    preferences_file: Path = BASE_DIR / "config" / "preferences.json"
    sources_file: Path = BASE_DIR / "config" / "sources.json"

    resume_pdf_file: Path = BASE_DIR / "resumes" / "resume.pdf"
    candidate_profile_file: Path = BASE_DIR / "resumes" / "candidate_profile.json"

    jobs_file: Path = BASE_DIR / "data" / "jobs.jsonl"
    relevant_jobs_file: Path = BASE_DIR / "data" / "relevant_jobs.jsonl"
    undated_new_jobs_file: Path = BASE_DIR / "data" / "undated_new_jobs.jsonl"
    abroad_jobs_file: Path = BASE_DIR / "data" / "abroad_jobs.jsonl"
    evaluations_file: Path = BASE_DIR / "data" / "evaluations.jsonl"
    applications_file: Path = BASE_DIR / "data" / "applications.jsonl"
    notifications_file: Path = BASE_DIR / "data" / "notifications.jsonl"
    pending_ai_file: Path = BASE_DIR / "data" / "pending_ai.jsonl"
    seen_jobs_file: Path = BASE_DIR / "data" / "seen_jobs.json"
    source_state_file: Path = BASE_DIR / "data" / "source_state.json"
    failed_jobs_file: Path = BASE_DIR / "data" / "failed_jobs.jsonl"
    search_metrics_file: Path = BASE_DIR / "data" / "search_metrics.json"
    search_runs_file: Path = BASE_DIR / "data" / "search_runs.jsonl"
    ai_requirements_file: Path = BASE_DIR / "data" / "ai_engineer_requirements.json"

    @model_validator(mode="after")
    def _align_data_subpaths(self) -> "Settings":
        """Keep abroad_jobs_file inside custom test/staging data_dir when omitted."""
        if "abroad_jobs_file" not in self.model_fields_set and self.data_dir != BASE_DIR / "data":
            self.abroad_jobs_file = self.data_dir / "abroad_jobs.jsonl"
        return self

    def ensure_directories(self) -> None:
        """Create required runtime directories if they do not exist."""
        for directory in (
            self.config_dir,
            self.data_dir,
            self.raw_data_dir,
            self.logs_dir,
            self.backups_dir,
            self.resumes_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    settings = Settings()
    settings.ensure_directories()
    return settings
