"""Environment-based configuration. All settings use the ``ATLAS_`` prefix."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEV_SECRET = "dev-only-insecure-secret-change-me-0123456789"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ATLAS_", env_file=".env", extra="ignore")

    env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    log_json: bool = True

    database_url: str = "sqlite+pysqlite:///./atlas_dev.db"
    redis_url: str | None = None
    neo4j_url: str | None = None
    neo4j_user: str = "neo4j"
    neo4j_password: SecretStr = SecretStr("")
    opensearch_url: str | None = None
    kafka_bootstrap: str | None = None

    jwt_secret: SecretStr = SecretStr(_DEV_SECRET)
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = Field(default=60, ge=1, le=1440)

    rate_limit_per_minute: int = Field(default=120, ge=1)
    login_rate_limit_per_minute: int = Field(default=10, ge=1)
    max_upload_mb: int = Field(default=50, ge=1)
    cors_origins: list[str] = ["http://localhost:5173"]

    data_dir: str = "./data"
    # Remote ingestion is deny-by-default. Hosts must be listed explicitly; DB sources are selected by alias only
    # (connection strings never travel through the API).
    ingest_rest_allowed_hosts: list[str] = []
    collect_allowed_hosts: list[str] = ["api.gleif.org"]  # hosts the open-data collectors may contact
    ingest_db_aliases: dict[str, str] = {}
    ingest_rest_max_mb: int = Field(default=20, ge=1)

    bootstrap_admin_password: SecretStr | None = None

    @model_validator(mode="after")
    def _forbid_dev_secret_in_production(self) -> Settings:
        if self.env == "production" and self.jwt_secret.get_secret_value() == _DEV_SECRET:
            raise ValueError("ATLAS_JWT_SECRET must be set to a non-default value in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
