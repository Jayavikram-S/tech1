"""Application configuration loaded from environment variables."""

from functools import lru_cache
import json
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
DEFAULT_ENV_FILE = BACKEND_DIR / ".env"


class Settings(BaseSettings):
    """Centralized application settings sourced from environment variables."""

    model_config = SettingsConfigDict(
        env_file=DEFAULT_ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    APP_NAME: str = "NEXUS AI Control Tower"
    APP_VERSION: str = "0.1.0"
    APP_DESCRIPTION: str = (
        "Centralized multi-agent orchestration, monitoring, failure analysis, "
        "and human-in-the-loop control backend."
    )
    ENVIRONMENT: Literal["development", "staging", "production", "test"] = "development"
    DEBUG: bool = True

    HOST: str = "0.0.0.0"
    PORT: int = Field(default=8000, ge=1, le=65535)

    API_V1_PREFIX: str = "/api/v1"
    WS_V1_PREFIX: str = "/api/v1/ws"
    DOCS_URL: str = "/docs"
    REDOC_URL: str = "/redoc"
    OPENAPI_URL: str = "/openapi.json"

    CORS_ORIGINS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:5500",
            "http://127.0.0.1:5500",
            "http://localhost:8000",
            "http://127.0.0.1:8000",
            "http://localhost:8080",
            "http://127.0.0.1:8080",
            "null",
        ]
    )
    CORS_ALLOW_CREDENTIALS: bool = True
    CORS_ALLOW_METHODS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
    )
    CORS_ALLOW_HEADERS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["*"]
    )

    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    LOG_FORMAT: Literal["text", "json"] = "text"
    REGISTER_DEFAULT_MOCK_AGENTS: bool = True
    SEED_DEMO_DATA: bool = False
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_REQUESTS_PER_MINUTE: int = Field(default=240, ge=10, le=100000)
    RATE_LIMIT_AUTH_REQUESTS_PER_MINUTE: int = Field(default=30, ge=5, le=10000)
    HEARTBEAT_STALE_SECONDS: int = Field(default=60, ge=5, le=86400)
    HEARTBEAT_SWEEP_INTERVAL_SECONDS: int = Field(default=30, ge=5, le=3600)
    HEARTBEAT_MISS_TOLERANCE: int = Field(default=2, ge=1, le=20)
    TASK_TIMEOUT_SECONDS: int = Field(default=300, ge=1, le=86400)
    REPEATED_FAILURE_THRESHOLD: int = Field(default=3, ge=2, le=50)
    REPEATED_FAILURE_WINDOW_MINUTES: int = Field(default=60, ge=1, le=10080)
    PROVIDER_PRICING_CONFIG: dict[str, dict[str, Any]] = Field(default_factory=dict)

    DATABASE_URL: str = ""
    DB_ECHO: bool = False
    DB_POOL_SIZE: int = Field(default=10, ge=1, le=100)
    DB_MAX_OVERFLOW: int = Field(default=20, ge=0, le=100)
    DB_CONNECT_TIMEOUT: int = Field(default=3, ge=1, le=60)
    JWT_SECRET_KEY: SecretStr | None = None
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=30, ge=1, le=10080)

    @field_validator("CORS_ORIGINS", "CORS_ALLOW_METHODS", "CORS_ALLOW_HEADERS", mode="before")
    @classmethod
    def parse_string_list(cls, value: Any) -> list[str]:
        """Parse either JSON array strings or comma-separated strings into a list."""
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    return [str(item).strip() for item in parsed if str(item).strip()]
            return [item.strip() for item in raw.split(",") if item.strip()]
        raise ValueError("Expected a list of strings or a comma-separated string.")

    @field_validator("API_V1_PREFIX")
    @classmethod
    def validate_api_prefix(cls, value: str) -> str:
        """Ensure the API prefix starts with '/' and has no trailing slash."""
        cleaned = value.strip()
        if not cleaned.startswith("/"):
            cleaned = f"/{cleaned}"
        return cleaned.rstrip("/") or "/api/v1"

    def validate_production_security(self) -> list[str]:
        """Return security configuration errors when running in production."""
        issues: list[str] = []
        if self.ENVIRONMENT != "production":
            return issues
        if self.DEBUG:
            issues.append("DEBUG must be false in production.")
        secret = self.JWT_SECRET_KEY.get_secret_value() if self.JWT_SECRET_KEY else ""
        if len(secret) < 32 or "change" in secret.lower() or "dev-only" in secret.lower():
            issues.append("JWT_SECRET_KEY must be a strong 32+ char secret in production.")
        if "*" in self.CORS_ORIGINS and self.CORS_ALLOW_CREDENTIALS:
            issues.append("CORS_ORIGINS cannot include '*' when CORS_ALLOW_CREDENTIALS is true.")
        if "null" in self.CORS_ORIGINS:
            issues.append("CORS_ORIGINS should not allow 'null' origin in production.")
        if not self.DATABASE_URL or "sqlite" in self.DATABASE_URL.lower():
            issues.append("DATABASE_URL must point to PostgreSQL in production.")
        return issues


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
