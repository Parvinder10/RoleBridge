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

    # Search & embedding configuration
    embedding_provider: str = "hashing_384"
    embedding_model: str = "rolebridge-hash-384"
    embedding_model_version: str = "1.0.0"
    embedding_dimension: int = 384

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
