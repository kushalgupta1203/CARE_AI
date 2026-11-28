"""Application settings, loaded from environment / .env via pydantic-settings."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Typed application configuration. Secrets use ``SecretStr`` so they never
    appear in ``repr`` or logs."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    # Database
    mongodb_uri: SecretStr = Field(
        default=SecretStr("mongodb://localhost:27017"),
        validation_alias=AliasChoices("MONGO_URI", "MONGODB_URI"),
    )
    db_name: str = Field(default="care_ai", validation_alias="DB_NAME")

    # Auth
    jwt_secret: SecretStr = Field(default=SecretStr(""), validation_alias="JWT_SECRET")
    jwt_algorithm: str = Field(default="HS256", validation_alias="JWT_ALGORITHM")
    access_token_expire_minutes: int = Field(
        default=30, validation_alias="ACCESS_TOKEN_EXPIRE_MINUTES"
    )
    refresh_token_expire_days: int = Field(
        default=7, validation_alias="REFRESH_TOKEN_EXPIRE_DAYS"
    )

    # LLM
    llm_provider: Literal["gemini", "ollama"] = Field(
        default="gemini", validation_alias="LLM_PROVIDER"
    )
    google_api_key: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    )
    # Empty means "use the provider default" (see llm_factory.default_model).
    llm_model: str = Field(default="", validation_alias="LLM_MODEL")
    llm_temperature: float = Field(default=0.2, validation_alias="LLM_TEMPERATURE")
    llm_max_retries: int = Field(default=3, validation_alias="LLM_MAX_RETRIES")
    ollama_base_url: str = Field(
        default="http://localhost:11434", validation_alias="OLLAMA_BASE_URL"
    )

    # RAG
    embedding_model: str = Field(
        default="sentence-transformers/all-MiniLM-L6-v2",
        validation_alias="EMBEDDING_MODEL",
    )

    chunk_size: int = Field(default=800, validation_alias="CHUNK_SIZE")
    chunk_overlap: int = Field(default=120, validation_alias="CHUNK_OVERLAP")
    rag_top_k: int = Field(default=4, validation_alias="RAG_TOP_K")
    # Minimum cosine similarity for a chunk to count as evidence.
    rag_min_score: float = Field(default=0.40, validation_alias="RAG_MIN_SCORE")

    # Observability
    log_level: str = Field(default="INFO", validation_alias="LOG_LEVEL")
    log_json: bool = Field(default=False, validation_alias="LOG_JSON")
    langsmith_api_key: SecretStr = Field(
        default=SecretStr(""), validation_alias="LANGSMITH_API_KEY"
    )
    langsmith_tracing: bool = Field(default=False, validation_alias="LANGSMITH_TRACING")
    langsmith_project: str = Field(default="care-ai", validation_alias="LANGSMITH_PROJECT")

    # Start the AI workflow automatically when a grievance is submitted.
    auto_run_workflow: bool = Field(default=True, validation_alias="AUTO_RUN_WORKFLOW")

    # Optional OpenTelemetry OTLP/HTTP endpoint, e.g. http://localhost:4318/v1/traces
    otel_endpoint: str = Field(default="", validation_alias="OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")

    # Agent execution limits
    refund_auto_limit: float = Field(default=100.0, validation_alias="REFUND_AUTO_LIMIT")
    max_agent_iterations: int = Field(default=15, validation_alias="MAX_AGENT_ITERATIONS")
    max_llm_calls_per_workflow: int = Field(
        default=20, validation_alias="MAX_LLM_CALLS_PER_WORKFLOW"
    )
    workflow_timeout_seconds: int = Field(
        default=120, validation_alias="WORKFLOW_TIMEOUT_SECONDS"
    )
    token_budget: int = Field(default=50_000, validation_alias="TOKEN_BUDGET")

    # Uploads / storage
    max_file_size_mb: int = Field(default=10, validation_alias="MAX_FILE_SIZE_MB")
    documents_dir: Path = PROJECT_ROOT / "data" / "documents"
    attachments_dir: Path = PROJECT_ROOT / "data" / "attachments"
    faiss_dir: Path = PROJECT_ROOT / "data" / "faiss_indexes"

    @field_validator("mongodb_uri")
    @classmethod
    def _validate_mongo_uri(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value().strip().strip("\"'")
        if not raw.startswith(("mongodb://", "mongodb+srv://")):
            raise ValueError("MONGO_URI must start with 'mongodb://' or 'mongodb+srv://'")
        return SecretStr(raw)

    @field_validator("log_level")
    @classmethod
    def _normalise_log_level(cls, value: str) -> str:
        level = value.upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError(f"Invalid LOG_LEVEL: {value}")
        return level


@lru_cache
def get_settings() -> Settings:
    """Return the cached application settings."""
    return Settings()
