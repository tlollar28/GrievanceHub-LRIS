"""Typed application Settings owner.

Configuration is loaded from the process environment after an explicit dotenv
initialization step. This module must not import database engines, AI clients,
or route modules.
"""

from __future__ import annotations

import os
import json
import math
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator


PROJECT_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_DATABASE_URL = (
    "postgresql+psycopg://grievancehub_user"
    "@localhost:5432/grievancehub"
)

# Default request timeout and retry limits; embedding defaults are tighter.
DEFAULT_OPENAI_TIMEOUT_SECONDS = 600.0
DEFAULT_OPENAI_MAX_RETRIES = 2
DEFAULT_OPENAI_RETRY_BACKOFF_SECONDS = 0.5
DEFAULT_EMBEDDING_TIMEOUT_SECONDS = 20.0
DEFAULT_EMBEDDING_MAX_RETRIES = 1
DEFAULT_EMBEDDING_BATCH_SIZE = 256
DEFAULT_EMBEDDING_DIMENSIONS = 1536
DEFAULT_CHAT_MODEL = "gpt-4o-mini"
DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"

# Upper bounds are deliberately wide so legitimate production overrides are not
# rejected. Zero/negative/nonsense values fail fast.
MAX_TIMEOUT_SECONDS = 3600.0
MAX_RETRY_COUNT = 20
MAX_RETRY_BACKOFF_SECONDS = 60.0
MAX_EMBEDDING_BATCH_SIZE = 2048
MAX_EMBEDDING_DIMENSIONS = 8192
MAX_POOL_SIZE = 256
MAX_POOL_OVERFLOW = 256
MAX_POOL_TIMEOUT_SECONDS = 600.0
MAX_POOL_RECYCLE_SECONDS = 604_800
MAX_UPLOAD_BYTES = 1_073_741_824
MAX_ATTACHMENT_COUNT = 64
MAX_RETRIEVAL_QUERY_CHARS = 100_000
MAX_RETRIEVAL_LIMIT = 10_000
MAX_RETRIEVAL_TEXT_CHARS = 1_000_000
MAX_LEGACY_PROVIDER_CALLS = 10_000
MAX_LEGACY_CANDIDATE_CHUNKS = 100_000

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})

_ENV_INITIALIZED = False
_SETTINGS = None
_SECRET_REPR = "**********"
_SETTINGS_LOCK = threading.Lock()


class SettingsError(ValueError):
    """Invalid application configuration. Messages never include secrets."""


def initialize_environment(
    *,
    dotenv_path: Path | str | None = None,
    override: bool = False,
) -> None:
    """Load `.env` once before any environment-dependent infrastructure."""

    global _ENV_INITIALIZED
    path = Path(dotenv_path) if dotenv_path is not None else PROJECT_ROOT / ".env"
    with _SETTINGS_LOCK:
        load_dotenv(path, override=override)
        _ENV_INITIALIZED = True


def environment_initialized() -> bool:
    return _ENV_INITIALIZED


def _strip_env(name: str) -> str | None:
    value = os.getenv(name)
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _env_str(name: str, default: str) -> str:
    value = _strip_env(name)
    return default if value is None else value


def _env_int(name: str, default: int) -> int:
    value = _strip_env(name)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise SettingsError(f"Invalid integer configuration for {name}.") from exc


def _env_float(name: str, default: float) -> float:
    value = _strip_env(name)
    if value is None:
        return default
    try:
        return float(value)
    except ValueError as exc:
        raise SettingsError(f"Invalid numeric configuration for {name}.") from exc


def _parse_bool(name: str, raw: str) -> bool:
    folded = raw.strip().casefold()
    if folded in _TRUE_VALUES:
        return True
    if folded in _FALSE_VALUES:
        return False
    raise SettingsError(f"Invalid boolean configuration for {name}.")


def _env_bool(name: str, default: bool) -> bool:
    value = _strip_env(name)
    if value is None:
        return default
    return _parse_bool(name, value)


def _env_optional_bool(name: str) -> bool | None:
    raw = os.getenv(name)
    if raw is None:
        return None
    stripped = raw.strip()
    if not stripped:
        raise SettingsError(f"Invalid boolean configuration for {name}.")
    return _parse_bool(name, stripped)


def _env_secret(name: str) -> SecretStr | None:
    value = _strip_env(name)
    if value is None:
        return None
    return SecretStr(value)


def _env_csv(name: str) -> tuple[str, ...]:
    value = _strip_env(name)
    if value is None:
        return ()
    return tuple(item.strip() for item in value.split(",") if item.strip())


def _redact_database_url(url: str) -> str:
    try:
        parts = urlsplit(url)
    except ValueError:
        return _SECRET_REPR
    if not parts.password:
        return url
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    user = parts.username or ""
    netloc = f"{user}:{_SECRET_REPR}@{host}" if user else f":{_SECRET_REPR}@{host}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


class RetrievalBudgetSettings(BaseModel):
    """Existing retrieval budgets. Numerical policy is unchanged in R1."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled_agents: tuple[str, ...] = (
        "ContractAgent",
        "SupervisorManualAgent",
        "ArbitrationAgent",
    )
    max_query_chars: int = Field(default=2_000, ge=1, le=MAX_RETRIEVAL_QUERY_CHARS)
    default_candidate_limit: int = Field(default=48, ge=1, le=MAX_RETRIEVAL_LIMIT)
    max_candidate_limit: int = Field(default=96, ge=1, le=MAX_RETRIEVAL_LIMIT)
    default_per_agent_result_limit: int = Field(default=8, ge=1, le=MAX_RETRIEVAL_LIMIT)
    max_per_agent_result_limit: int = Field(default=16, ge=1, le=MAX_RETRIEVAL_LIMIT)
    default_total_result_limit: int = Field(default=12, ge=1, le=MAX_RETRIEVAL_LIMIT)
    max_total_result_limit: int = Field(default=24, ge=1, le=MAX_RETRIEVAL_LIMIT)
    default_per_source_result_limit: int = Field(default=3, ge=1, le=MAX_RETRIEVAL_LIMIT)
    max_per_source_result_limit: int = Field(default=5, ge=1, le=MAX_RETRIEVAL_LIMIT)
    max_source_domains: int = Field(default=3, ge=1, le=MAX_RETRIEVAL_LIMIT)
    max_source_filters: int = Field(default=16, ge=1, le=MAX_RETRIEVAL_LIMIT)
    max_chunk_text_chars: int = Field(default=6_000, ge=1, le=MAX_RETRIEVAL_TEXT_CHARS)
    max_response_text_chars: int = Field(
        default=60_000,
        ge=1,
        le=MAX_RETRIEVAL_TEXT_CHARS,
    )
    min_candidate_similarity: float = Field(default=0.45, ge=0.0, le=1.0)
    legacy_max_decomposed_issues: int = Field(default=8, ge=1, le=MAX_RETRIEVAL_LIMIT)
    legacy_max_queries_per_issue: int = Field(default=6, ge=1, le=MAX_RETRIEVAL_LIMIT)
    legacy_max_global_expanded_queries: int = Field(
        default=8,
        ge=1,
        le=MAX_RETRIEVAL_LIMIT,
    )
    legacy_max_backfill_queries: int = Field(default=8, ge=1, le=MAX_RETRIEVAL_LIMIT)
    legacy_max_total_embedding_calls: int = Field(
        default=48,
        ge=1,
        le=MAX_RETRIEVAL_LIMIT,
    )
    legacy_max_provider_calls: int = Field(
        default=128,
        ge=1,
        le=MAX_LEGACY_PROVIDER_CALLS,
    )
    legacy_max_total_candidate_chunks: int = Field(
        default=500,
        ge=1,
        le=MAX_LEGACY_CANDIDATE_CHUNKS,
    )
    legacy_max_limit_per_source: int = Field(default=8, ge=1, le=MAX_RETRIEVAL_LIMIT)


class Settings(BaseModel):
    """Single typed owner for environment-backed application configuration."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    app_env: str = "development"
    debug: bool = False
    analysis_timing_override: bool | None = None

    database_url: str = DEFAULT_DATABASE_URL
    db_pool_pre_ping: bool = True
    db_pool_size: int = Field(default=5, ge=1, le=MAX_POOL_SIZE)
    db_max_overflow: int = Field(default=10, ge=0, le=MAX_POOL_OVERFLOW)
    db_pool_timeout: float = Field(default=30.0, gt=0, le=MAX_POOL_TIMEOUT_SECONDS)
    db_pool_recycle: int = Field(default=-1, ge=-1, le=MAX_POOL_RECYCLE_SECONDS)

    openai_api_key: SecretStr | None = None
    openai_chat_model: str = DEFAULT_CHAT_MODEL
    openai_embedding_model: str = DEFAULT_EMBEDDING_MODEL
    openai_embedding_dimensions: int = Field(
        default=DEFAULT_EMBEDDING_DIMENSIONS,
        ge=1,
        le=MAX_EMBEDDING_DIMENSIONS,
    )
    ai_total_timeout_seconds: float = Field(default=120.0, gt=0, le=600)
    ai_max_attempts: int = Field(default=64, ge=1, le=200)
    ai_max_concurrency: int = Field(default=4, ge=1, le=32)
    ai_max_output_tokens: int = Field(default=16384, ge=1, le=65536)
    ai_max_total_tokens: int = Field(default=100000, ge=1, le=1000000)
    ai_max_cost_usd: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    ingestion_total_timeout_seconds: float = Field(default=900.0, gt=0, le=7200)
    ingestion_max_attempts: int = Field(default=2000, ge=1, le=100000)
    ingestion_max_total_tokens: int = Field(default=2000000, ge=1, le=100000000)
    ingestion_max_cost_usd: float | None = Field(default=None, gt=0, allow_inf_nan=False)

    # Explicit operator-supplied input/output USD per million tokens. No guessed prices.
    ai_model_prices: dict[str, tuple[float, float]] = Field(default_factory=dict)

    @field_validator("ai_model_prices")
    @classmethod
    def validate_ai_prices(cls, value):
        if any(not math.isfinite(rate) or rate < 0 for rates in value.values() for rate in rates):
            raise ValueError("AI model prices must be finite nonnegative rates")
        return value

    openai_timeout_seconds: float = Field(
        default=DEFAULT_OPENAI_TIMEOUT_SECONDS,
        gt=0,
        le=MAX_TIMEOUT_SECONDS,
    )
    openai_max_retries: int = Field(
        default=DEFAULT_OPENAI_MAX_RETRIES,
        ge=0,
        le=MAX_RETRY_COUNT,
    )
    openai_retry_backoff_seconds: float = Field(
        default=DEFAULT_OPENAI_RETRY_BACKOFF_SECONDS,
        ge=0,
        le=MAX_RETRY_BACKOFF_SECONDS,
    )
    embedding_timeout_seconds: float = Field(
        default=DEFAULT_EMBEDDING_TIMEOUT_SECONDS,
        gt=0,
        le=MAX_TIMEOUT_SECONDS,
    )
    embedding_max_retries: int = Field(
        default=DEFAULT_EMBEDDING_MAX_RETRIES,
        ge=0,
        le=MAX_RETRY_COUNT,
    )
    embedding_batch_size: int = Field(
        default=DEFAULT_EMBEDDING_BATCH_SIZE,
        ge=1,
        le=MAX_EMBEDDING_BATCH_SIZE,
    )

    cors_allowed_origins: tuple[str, ...] = ()

    case_asset_max_upload_bytes: int = Field(
        default=25 * 1024 * 1024,
        ge=1,
        le=MAX_UPLOAD_BYTES,
    )
    global_assistant_max_upload_bytes: int = Field(
        default=10 * 1024 * 1024,
        ge=1,
        le=MAX_UPLOAD_BYTES,
    )
    global_assistant_max_text_bytes: int = Field(
        default=20_000,
        ge=1,
        le=MAX_UPLOAD_BYTES,
    )
    global_assistant_max_attachments: int = Field(
        default=8,
        ge=1,
        le=MAX_ATTACHMENT_COUNT,
    )
    global_assistant_image_max_bytes: int = Field(
        default=10 * 1024 * 1024,
        ge=1,
        le=MAX_UPLOAD_BYTES,
    )

    grievancehub_api_key: SecretStr | None = None
    grievancehub_admin_api_key: SecretStr | None = None

    retrieval: RetrievalBudgetSettings = Field(default_factory=RetrievalBudgetSettings)

    @field_validator("db_pool_recycle")
    @classmethod
    def _valid_pool_recycle(cls, value: int) -> int:
        # SQLAlchemy: -1 disables recycle; otherwise a positive interval in seconds.
        if value == -1 or value >= 1:
            return value
        raise ValueError("db_pool_recycle must be -1 (disabled) or >= 1 seconds")

    @property
    def analysis_timing_enabled(self) -> bool:
        if self.analysis_timing_override is not None:
            return self.analysis_timing_override
        return self.app_env.strip().casefold() != "production"

    @property
    def is_postgresql(self) -> bool:
        return self.database_url.strip().lower().startswith("postgresql")

    def openai_api_key_value(self) -> str | None:
        if self.openai_api_key is None:
            return None
        return self.openai_api_key.get_secret_value()

    def grievancehub_api_key_value(self) -> str | None:
        if self.grievancehub_api_key is None:
            return None
        return self.grievancehub_api_key.get_secret_value()

    def grievancehub_admin_api_key_value(self) -> str | None:
        if self.grievancehub_admin_api_key is None:
            return None
        return self.grievancehub_admin_api_key.get_secret_value()

    def safe_dict(self) -> dict[str, Any]:
        payload = self.model_dump(mode="python")
        for key in (
            "openai_api_key",
            "grievancehub_api_key",
            "grievancehub_admin_api_key",
        ):
            if payload.get(key) is not None:
                payload[key] = _SECRET_REPR
        payload["database_url"] = _redact_database_url(self.database_url)
        return payload

    def __repr__(self) -> str:
        return f"Settings({self.safe_dict()!r})"

    def __str__(self) -> str:
        return repr(self)

    @classmethod
    def from_environ(cls) -> "Settings":
        return cls(
            app_env=_env_str("APP_ENV", "development"),
            debug=_env_bool("DEBUG", False),
            analysis_timing_override=_env_optional_bool("GRIEVANCEHUB_ANALYSIS_TIMING"),
            database_url=_env_str("DATABASE_URL", DEFAULT_DATABASE_URL),
            db_pool_pre_ping=_env_bool("DB_POOL_PRE_PING", True),
            db_pool_size=_env_int("DB_POOL_SIZE", 5),
            db_max_overflow=_env_int("DB_MAX_OVERFLOW", 10),
            db_pool_timeout=_env_float("DB_POOL_TIMEOUT", 30.0),
            db_pool_recycle=_env_int("DB_POOL_RECYCLE", -1),
            openai_api_key=_env_secret("OPENAI_API_KEY"),
            openai_chat_model=_env_str("OPENAI_CHAT_MODEL", DEFAULT_CHAT_MODEL),
            openai_embedding_model=_env_str(
                "OPENAI_EMBEDDING_MODEL",
                DEFAULT_EMBEDDING_MODEL,
            ),
            openai_embedding_dimensions=_env_int(
                "OPENAI_EMBEDDING_DIMENSIONS",
                DEFAULT_EMBEDDING_DIMENSIONS,
            ),
            ai_total_timeout_seconds=_env_float("AI_TOTAL_TIMEOUT_SECONDS", 120.0),
            ai_max_attempts=_env_int("AI_MAX_ATTEMPTS", 64),
            ingestion_total_timeout_seconds=_env_float("INGESTION_TOTAL_TIMEOUT_SECONDS", 900.0),
            ingestion_max_attempts=_env_int("INGESTION_MAX_ATTEMPTS", 2000),
            ingestion_max_total_tokens=_env_int("INGESTION_MAX_TOTAL_TOKENS", 2000000),
            ingestion_max_cost_usd=_env_float("INGESTION_MAX_COST_USD", 1.0) if _strip_env("INGESTION_MAX_COST_USD") else None,

            ai_max_concurrency=_env_int("AI_MAX_CONCURRENCY", 4),
            ai_max_output_tokens=_env_int("AI_MAX_OUTPUT_TOKENS", 16384),
            ai_max_total_tokens=_env_int("AI_MAX_TOTAL_TOKENS", 100000),
            ai_max_cost_usd=_env_float("AI_MAX_COST_USD", 1.0) if _strip_env("AI_MAX_COST_USD") else None,
            ai_model_prices=json.loads(_env_str("AI_MODEL_PRICES", "{}")),
            openai_timeout_seconds=_env_float(
                "OPENAI_TIMEOUT_SECONDS",
                DEFAULT_OPENAI_TIMEOUT_SECONDS,
            ),
            openai_max_retries=_env_int(
                "OPENAI_MAX_RETRIES",
                DEFAULT_OPENAI_MAX_RETRIES,
            ),
            openai_retry_backoff_seconds=_env_float(
                "OPENAI_RETRY_BACKOFF_SECONDS",
                DEFAULT_OPENAI_RETRY_BACKOFF_SECONDS,
            ),
            embedding_timeout_seconds=_env_float(
                "OPENAI_EMBEDDING_TIMEOUT_SECONDS",
                DEFAULT_EMBEDDING_TIMEOUT_SECONDS,
            ),
            embedding_max_retries=_env_int(
                "OPENAI_EMBEDDING_MAX_RETRIES",
                DEFAULT_EMBEDDING_MAX_RETRIES,
            ),
            embedding_batch_size=_env_int(
                "OPENAI_EMBEDDING_BATCH_SIZE",
                DEFAULT_EMBEDDING_BATCH_SIZE,
            ),
            cors_allowed_origins=_env_csv("CORS_ALLOWED_ORIGINS"),
            case_asset_max_upload_bytes=_env_int(
                "CASE_ASSET_MAX_UPLOAD_BYTES",
                25 * 1024 * 1024,
            ),
            global_assistant_max_upload_bytes=_env_int(
                "GLOBAL_ASSISTANT_MAX_UPLOAD_BYTES",
                10 * 1024 * 1024,
            ),
            global_assistant_max_text_bytes=_env_int(
                "GLOBAL_ASSISTANT_MAX_TEXT_BYTES",
                20_000,
            ),
            global_assistant_max_attachments=_env_int(
                "GLOBAL_ASSISTANT_MAX_ATTACHMENTS",
                8,
            ),
            global_assistant_image_max_bytes=_env_int(
                "GLOBAL_ASSISTANT_IMAGE_MAX_BYTES",
                10 * 1024 * 1024,
            ),
            grievancehub_api_key=_env_secret("GRIEVANCEHUB_API_KEY"),
            grievancehub_admin_api_key=_env_secret("GRIEVANCEHUB_ADMIN_API_KEY"),
            retrieval=RetrievalBudgetSettings(),
        )


def get_settings() -> Settings:
    """Return the process Settings, initializing environment first if needed."""

    global _SETTINGS, _ENV_INITIALIZED
    existing = _SETTINGS
    if existing is not None:
        return existing
    with _SETTINGS_LOCK:
        if _SETTINGS is None:
            if not _ENV_INITIALIZED:
                path = PROJECT_ROOT / ".env"
                load_dotenv(path, override=False)
                _ENV_INITIALIZED = True
            _SETTINGS = Settings.from_environ()
        return _SETTINGS


def reset_settings(*, reload_environment: bool = False) -> None:
    """Drop cached Settings. Tests use this after changing process env vars."""

    global _SETTINGS, _ENV_INITIALIZED
    with _SETTINGS_LOCK:
        _SETTINGS = None
        if reload_environment:
            _ENV_INITIALIZED = False
