"""Typed runtime configuration for Scholium API and workers."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        enable_decoding=False,
    )

    app_name: str = "Scholium"
    app_env: Literal["development", "test", "production"] = "development"
    debug: bool = False
    log_level: str = "INFO"

    api_host: str = "127.0.0.1"
    api_port: int = 8000
    public_api_url: str = "http://localhost:8000"
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )

    # Database: PostgreSQL + pgvector primary; SQLite+aiosqlite supported for zero-infra dev/tests
    database_url: str = f"sqlite+aiosqlite:///{REPO_ROOT / 'local_data' / 'scholium.db'}"

    # Queue & PubSub: Redis/ARQ primary; in-process async runner for zero-infra dev/tests
    queue_backend: Literal["redis", "inprocess"] = "inprocess"
    redis_url: str | None = None

    # Object Storage: S3/MinIO primary; local filesystem object store for zero-infra dev/tests
    storage_backend: Literal["s3", "local"] = "local"
    local_storage_dir: Path = REPO_ROOT / "local_data" / "objects"
    s3_endpoint_url: str | None = None
    s3_bucket: str = "scholium-pdfs"
    s3_access_key: str | None = None
    s3_secret_key: SecretStr | None = None
    s3_region: str = "us-east-1"

    # Auth
    jwt_secret_key: SecretStr = SecretStr("dev-only-change-before-production-000000000000000000")
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 720

    # AI / LLM & Embeddings
    llm_provider: Literal["gemini", "openai", "local_extractive"] = "gemini"
    google_api_key: SecretStr | None = None
    gemini_model: str = "gemini-2.5-flash"
    gemini_embedding_model: str = "gemini-embedding-001"
    openai_api_key: SecretStr | None = None
    openai_base_url: str | None = None
    openai_model: str = "gpt-4o-mini"
    openai_embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int = 768

    # RAG & Verification
    chunk_size: int = 900
    chunk_overlap: int = 150
    retrieval_top_k: int = 8
    retrieval_min_score: float = 0.25
    max_upload_mb: int = 50

    # n8n Automation Integration
    n8n_webhook_url: str | None = None
    n8n_webhook_secret: SecretStr | None = None
    n8n_ingest_token: SecretStr | None = None
    mastery_alert_threshold_pct: float = 70.0

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith("postgresql")

    @property
    def ai_configured(self) -> bool:
        if self.llm_provider == "gemini":
            return bool(self.google_api_key and self.google_api_key.get_secret_value())
        if self.llm_provider == "openai":
            return bool(self.openai_api_key and self.openai_api_key.get_secret_value())
        return True

    @field_validator("database_url", mode="before")
    @classmethod
    def _normalize_db_url(cls, val: object) -> object:
        if isinstance(val, str):
            trimmed = val.strip()
            if trimmed.startswith("postgres://"):
                return "postgresql+asyncpg://" + trimmed.removeprefix("postgres://")
            if trimmed.startswith("postgresql://"):
                return "postgresql+asyncpg://" + trimmed.removeprefix("postgresql://")
        return val

    @field_validator(
        "redis_url",
        "s3_endpoint_url",
        "s3_access_key",
        "s3_secret_key",
        "google_api_key",
        "openai_api_key",
        "openai_base_url",
        "n8n_webhook_url",
        "n8n_webhook_secret",
        "n8n_ingest_token",
        mode="before",
    )
    @classmethod
    def _empty_to_none(cls, val: object) -> object:
        if isinstance(val, str) and not val.strip():
            return None
        return val

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_cors(cls, val: object) -> object:
        if isinstance(val, str) and not val.strip().startswith("["):
            return [item.strip() for item in val.split(",") if item.strip()]
        if isinstance(val, str):
            return json.loads(val)
        return val

    @model_validator(mode="after")
    def _validate_runtime(self) -> Settings:
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap must be smaller than chunk_size")
        if self.queue_backend == "redis" and not self.redis_url:
            raise ValueError("REDIS_URL is required when QUEUE_BACKEND=redis")
        if self.storage_backend == "s3" and (not self.s3_access_key or not self.s3_secret_key):
            raise ValueError("S3_ACCESS_KEY and S3_SECRET_KEY are required when STORAGE_BACKEND=s3")
        if (
            self.app_env == "production"
            and "dev-only-change" in self.jwt_secret_key.get_secret_value()
        ):
            raise ValueError("Refusing to start in production with development JWT_SECRET_KEY")
        return self

    def ensure_local_dirs(self) -> None:
        if self.storage_backend == "local":
            self.local_storage_dir.mkdir(parents=True, exist_ok=True)
        if self.database_url.startswith("sqlite"):
            raw = self.database_url.split(":///", 1)[-1]
            if raw and raw != ":memory:":
                Path(raw).parent.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
