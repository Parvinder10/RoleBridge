from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration loaded strictly from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["development", "test", "production"] = "development"
    app_secret_key: str = Field(
        default="dev-only-insecure-secret-change-in-production-32bytes",
        min_length=32,
    )
    api_prefix: str = "/api/v1"
    database_url: str = (
        "postgresql+psycopg://rolebridge:change_me_in_local_env@localhost:5432/rolebridge"
    )
    cors_origins: str = "http://localhost:3000"

    # Cookie & session security settings.
    # Local HTTP dev requires COOKIE_SECURE=false; production HTTPS requires true.
    session_ttl_seconds: int = 3600
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    cookie_domain: str | None = None
    session_cookie_name: str = "rb_session"
    csrf_cookie_name: str = "rb_csrf"

    # Private resume storage & upload limits
    resume_storage_root: str = "./storage/resumes"
    resume_max_bytes: int = 10 * 1024 * 1024
    resume_max_active_per_candidate: int = 5

    # Private audio storage & retention
    audio_storage_root: str = "./storage/audio"
    audio_max_bytes: int = 25 * 1024 * 1024
    voice_retention_days: int = Field(default=90, ge=1, le=3650)

    # Universal ingestion & manual workspace (supports up to 100,000 rows per import)
    data_import_storage_root: str = "./storage/imports"
    data_export_storage_root: str = "./storage/exports"
    data_import_max_bytes: int = Field(default=100 * 1024 * 1024, ge=1024, le=500 * 1024 * 1024)
    data_import_max_rows: int = Field(default=100000, ge=1, le=500000)
    data_import_batch_size: int = Field(default=2000, ge=50, le=10000)

    # Background worker & lifecycle retention
    worker_lease_seconds: int = Field(default=120, ge=10, le=3600)
    worker_poll_interval_seconds: float = Field(default=2.0, ge=0.1, le=60.0)
    session_retention_days: int = Field(default=30, ge=1, le=365)

    # Search & embedding configuration
    embedding_provider: str = "hashing_384"
    embedding_model: str = "rolebridge-hash-384"
    embedding_model_version: str = "1.0.0"
    embedding_dimension: int = 384

    # Model management & MLOps LLM provider configuration
    llm_provider: str = "deterministic_local"
    llm_model_name: str = "deterministic_evidence_synthesizer"
    llm_model_version: str = "1.0.0"
    llm_endpoint_url: str = ""
    llm_api_key_env: str = ""
    llm_timeout_seconds: float = Field(default=10.0, ge=0.5, le=120.0)
    llm_max_retries: int = Field(default=2, ge=0, le=5)
    llm_input_cost_per_1k_usd: float | None = Field(default=None, ge=0.0)
    llm_output_cost_per_1k_usd: float | None = Field(default=None, ge=0.0)

    # Database pool & timeout settings
    db_pool_size: int = Field(default=5, ge=1, le=100)
    db_max_overflow: int = Field(default=10, ge=0, le=100)
    db_pool_timeout: int = Field(default=30, ge=1, le=120)
    db_pool_recycle: int = Field(default=1800, ge=60, le=86400)
    db_statement_timeout_ms: int = Field(default=15000, ge=100, le=120000)

    # Reverse proxy & rate limiting (single-process in-memory limiter)
    trusted_proxy_ips: str = ""
    rate_limit_enabled: bool = True
    rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)
    rate_limit_auth_max: int = Field(default=20, ge=1, le=1000)
    rate_limit_upload_max: int = Field(default=25, ge=1, le=1000)
    rate_limit_search_max: int = Field(default=60, ge=1, le=5000)
    login_max_failures: int = Field(default=5, ge=1, le=100)
    login_lockout_seconds: int = Field(default=300, ge=1, le=86400)

    @property
    def trusted_proxy_ip_set(self) -> set[str]:
        return {ip.strip() for ip in self.trusted_proxy_ips.split(",") if ip.strip()}

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @model_validator(mode="after")
    def validate_production_safety(self) -> "Settings":
        if self.app_env == "production":
            if self.app_secret_key.startswith("dev-only-"):
                raise ValueError("APP_SECRET_KEY must be overridden in production.")
            if not self.cookie_secure:
                raise ValueError("COOKIE_SECURE must be true in production.")
            if "*" in self.cors_origin_list:
                raise ValueError("CORS_ORIGINS cannot contain '*' in production.")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
