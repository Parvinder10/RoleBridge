import ipaddress
import re
from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_TENANT_KEY_RE = re.compile(r"^[a-z0-9_-]{1,64}$")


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
    worker_inline_fallback_enabled: bool = False
    worker_stale_pending_seconds: int = Field(default=300, ge=10, le=86400)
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

    # Private storage backend ("local" for local dev / mounted disk; "supabase" for cloud)
    storage_backend: Literal["local", "supabase"] = "local"
    allow_local_ephemeral_storage: bool = False
    supabase_url: str = ""
    supabase_storage_bucket: str = "rolebridge-private"
    supabase_service_role_key_env: str = "SUPABASE_SERVICE_ROLE_KEY"

    # Demo login (explicitly opt-in; never grants ADMIN; guarded against real PII in prod)
    demo_login_enabled: bool = False
    allow_demo_login_in_production: bool = False
    demo_recruiter_email: str = "demo.recruiter@rolebridge.demo"
    demo_candidate_email: str = "demo.candidate@rolebridge.demo"

    # Server-authoritative single-organization scope and API docs visibility
    organization_tenant_key: str = "default"
    expose_api_docs_in_production: bool = False

    # Reverse proxy, trusted hosts & rate limiting (single-process in-memory limiter)
    trusted_proxy_ips: str = ""
    allowed_hosts: str = "*"
    rate_limit_enabled: bool = True
    rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)
    rate_limit_auth_max: int = Field(default=20, ge=1, le=1000)
    rate_limit_upload_max: int = Field(default=25, ge=1, le=1000)
    rate_limit_search_max: int = Field(default=60, ge=1, le=5000)
    rate_limit_webhook_max: int = Field(default=120, ge=1, le=5000)
    rate_limit_ai_max: int = Field(default=30, ge=1, le=1000)
    login_max_failures: int = Field(default=5, ge=1, le=100)
    login_lockout_seconds: int = Field(default=300, ge=1, le=86400)

    @property
    def trusted_proxy_ip_set(self) -> set[str]:
        return {ip.strip() for ip in self.trusted_proxy_ips.split(",") if ip.strip()}

    @property
    def allowed_host_list(self) -> list[str]:
        return [h.strip() for h in self.allowed_hosts.split(",") if h.strip()]

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @model_validator(mode="after")
    def validate_production_safety(self) -> "Settings":
        for raw_entry in self.trusted_proxy_ip_set:
            try:
                net = ipaddress.ip_network(raw_entry, strict=False)
            except ValueError as exc:
                raise ValueError(f"Invalid TRUSTED_PROXY_IPS entry '{raw_entry}'.") from exc
            min_prefix = 8 if net.version == 4 else 32
            if net.prefixlen < min_prefix:
                raise ValueError(f"Overly broad TRUSTED_PROXY_IPS CIDR '{raw_entry}' is forbidden.")
        if not _TENANT_KEY_RE.match(self.organization_tenant_key.strip()):
            raise ValueError("ORGANIZATION_TENANT_KEY must match ^[a-z0-9_-]{1,64}$.")
        if self.app_env == "production":
            if self.app_secret_key.startswith(("dev-only-", "change_me")):
                raise ValueError("APP_SECRET_KEY must be overridden in production.")
            if not self.cookie_secure:
                raise ValueError("COOKIE_SECURE must be true in production.")
            origins = self.cors_origin_list
            if not origins or "*" in origins:
                raise ValueError("CORS_ORIGINS must specify explicit origin(s) in production.")
            if any(not o.startswith("https://") for o in origins):
                raise ValueError("CORS_ORIGINS must use https:// in production.")
            hosts = self.allowed_host_list
            if not hosts or "*" in hosts:
                raise ValueError("ALLOWED_HOSTS must not contain '*' in production.")
            if (
                self.database_url.startswith("sqlite")
                or "change_me_in_local_env" in self.database_url
            ):
                raise ValueError(
                    "Production DATABASE_URL must point to PostgreSQL without defaults."
                )
            if self.storage_backend == "local" and not self.allow_local_ephemeral_storage:
                raise ValueError(
                    "Local ephemeral storage is disabled in production; set "
                    "STORAGE_BACKEND=supabase or mount a persistent disk with "
                    "ALLOW_LOCAL_EPHEMERAL_STORAGE=true."
                )
            if self.storage_backend == "supabase" and (
                not self.supabase_url.strip().startswith("https://")
                or not self.supabase_storage_bucket.strip()
            ):
                raise ValueError(
                    "STORAGE_BACKEND=supabase requires https:// SUPABASE_URL and "
                    "SUPABASE_STORAGE_BUCKET."
                )
            if self.demo_login_enabled and not self.allow_demo_login_in_production:
                raise ValueError(
                    "DEMO_LOGIN_ENABLED in production requires explicit "
                    "ALLOW_DEMO_LOGIN_IN_PRODUCTION=true on an isolated synthetic database."
                )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
