"""Application configuration powered by Pydantic Settings."""

from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.constants import Environment


class Settings(BaseSettings):
    """Centralized, environment-driven settings for PayFlow."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="PAYFLOW_",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_name: str = "PayFlow Enterprise Payment Processing Platform"
    app_version: str = "0.1.0"
    environment: Environment = Environment.DEVELOPMENT
    debug: bool = False
    api_v1_prefix: str = "/api/v1"
    host: str = "0.0.0.0"
    port: int = 8000
    allowed_origins: list[str] = Field(default_factory=lambda: ["http://localhost:8000", "http://127.0.0.1:8000"])

    # Database
    database_url: str = "sqlite:///./payflow_dev.db"
    db_echo: bool = False
    db_pool_size: int = 10
    db_max_overflow: int = 20

    # Redis / Cache
    redis_url: str = "redis://localhost:6379/0"
    cache_enabled: bool = False
    cache_default_ttl_seconds: int = 300

    # Security & JWT
    secret_key: str = "payflow-dev-secret-change-in-production-min-32-chars"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    password_min_length: int = 10
    bcrypt_rounds: int = 12
    max_failed_login_attempts: int = 5
    account_lockout_minutes: int = 15

    # Rate Limiting
    rate_limit_enabled: bool = True
    rate_limit_requests_per_minute: int = 120
    auth_rate_limit_per_minute: int = 20

    # Financial & Gateway Simulation
    default_currency: str = "USD"
    platform_fee_rate: Decimal = Decimal("0.0250")
    platform_fixed_fee: Decimal = Decimal("0.30")
    settlement_hold_hours: int = 24
    gateway_simulated_failure_rate: Decimal = Decimal("0.00")

    # Fraud & Risk Thresholds
    fraud_high_amount_threshold: Decimal = Decimal("10000.00")
    fraud_velocity_window_minutes: int = 10
    fraud_velocity_max_count: int = 5
    fraud_auto_block_score: int = 85
    fraud_review_score: int = 55

    # Audit & Compliance
    audit_retention_days: int = 2555  # 7 years
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_format: Literal["json", "text"] = "json"

    @field_validator("secret_key")
    @classmethod
    def validate_secret_key_length(cls, value: str) -> str:
        """Ensure JWT signing secret has sufficient entropy."""
        if len(value) < 32:
            raise ValueError("PAYFLOW_SECRET_KEY must be at least 32 characters long")
        return value

    @field_validator("platform_fee_rate")
    @classmethod
    def validate_fee_rate(cls, value: Decimal) -> Decimal:
        """Validate platform fee rate stays within 0% - 25%."""
        if value < Decimal("0") or value > Decimal("0.25"):
            raise ValueError("platform_fee_rate must be between 0 and 0.25")
        return value

    @property
    def is_sqlite(self) -> bool:
        """Return True if configured database is SQLite."""
        return self.database_url.startswith("sqlite")

    @property
    def is_production(self) -> bool:
        """Return True when running in production environment."""
        return self.environment == Environment.PRODUCTION


@lru_cache
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
