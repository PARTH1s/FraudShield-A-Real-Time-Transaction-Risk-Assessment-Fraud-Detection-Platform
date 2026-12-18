from functools import lru_cache
from urllib.parse import urlsplit, urlunsplit

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings, loaded from environment variables (and .env if present)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "FraudShield"
    app_env: str = "development"
    log_level: str = "INFO"
    api_v1_prefix: str = "/api/v1"

    database_url: str = "postgresql://frauduser:change-me@127.0.0.1:5433/fraudshield"
    redis_url: str = "redis://127.0.0.1:6379/0"
    # Connections per API process. With N uvicorn workers Postgres sees up to N * max_size,
    # which must stay below its max_connections (100 by default), with room for workers.
    db_pool_min_size: int = Field(default=1, ge=1)
    db_pool_max_size: int = Field(default=20, ge=1)
    # How long a request waits for a free connection before getting a 503.
    db_pool_timeout_seconds: float = Field(default=5.0, gt=0)

    jwt_secret_key: str = Field(min_length=16)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 7
    # Anyone who registers becomes an ANALYST and can see payments and resolve alerts. Handy
    # for trying the project out; turn it off on a public server (docker-compose.prod.yml does).
    allow_registration: bool = True

    # Fraud rules. Demo values, not a real fraud policy; tune them against labelled data.
    risk_review_threshold: int = Field(default=30, ge=0, le=100)
    risk_flag_threshold: int = Field(default=70, ge=0, le=100)
    rule_high_amount_score: int = Field(default=25, ge=0, le=100)
    rule_high_amount_multiplier: int = Field(default=5, ge=1)
    rule_high_amount_min_history: int = Field(default=5, ge=1)
    rule_high_velocity_score: int = Field(default=25, ge=0, le=100)
    rule_high_velocity_max_5m: int = Field(default=10, ge=1)
    rule_new_device_score: int = Field(default=15, ge=0, le=100)
    rule_new_country_score: int = Field(default=20, ge=0, le=100)

    # Final score = rule_weight * rule score + ml_weight * (ML probability * 100)
    risk_rule_weight: float = Field(default=0.4, ge=0, le=1)
    risk_ml_weight: float = Field(default=0.6, ge=0, le=1)
    model_path: str = "app/ml/artifacts/fraud-model-v1.0.0.joblib"

    # Background jobs (Celery). The broker defaults to Redis database 1 on REDIS_URL's server.
    celery_broker_url: str | None = None
    celery_task_always_eager: bool = False  # run tasks inline (tests only)
    outbox_relay_interval_seconds: int = Field(default=30, ge=1)
    outbox_stale_after_seconds: int = Field(default=60, ge=1)
    outbox_max_attempts: int = Field(default=10, ge=1)

    # Alert notifications: a signed JSON POST. If no URL is set, alerts are only logged.
    alert_webhook_url: str | None = None
    alert_webhook_secret: str | None = None
    alert_webhook_timeout_seconds: float = Field(default=3.0, gt=0)
    alert_notify_max_attempts: int = Field(default=5, ge=1)

    @property
    def broker_url(self) -> str:
        if self.celery_broker_url:
            return self.celery_broker_url
        return urlunsplit(urlsplit(self.redis_url)._replace(path="/1"))

    @model_validator(mode="after")
    def _thresholds_in_order(self) -> "Settings":
        if self.risk_review_threshold >= self.risk_flag_threshold:
            raise ValueError("RISK_REVIEW_THRESHOLD must be lower than RISK_FLAG_THRESHOLD")
        if abs(self.risk_rule_weight + self.risk_ml_weight - 1) > 1e-9:
            raise ValueError("RISK_RULE_WEIGHT and RISK_ML_WEIGHT must add up to 1")
        return self

    @model_validator(mode="after")
    def _no_example_secrets_in_production(self) -> "Settings":
        if self.app_env == "production":
            if "change-me" in self.jwt_secret_key:
                raise ValueError("JWT_SECRET_KEY still has the value from .env.example")
            if "change-me" in self.database_url:
                raise ValueError("DATABASE_URL still has the password from .env.example")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
