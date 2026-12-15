from functools import lru_cache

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

    jwt_secret_key: str = Field(min_length=16)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 7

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

    @model_validator(mode="after")
    def _thresholds_in_order(self) -> "Settings":
        if self.risk_review_threshold >= self.risk_flag_threshold:
            raise ValueError("RISK_REVIEW_THRESHOLD must be lower than RISK_FLAG_THRESHOLD")
        if abs(self.risk_rule_weight + self.risk_ml_weight - 1) > 1e-9:
            raise ValueError("RISK_RULE_WEIGHT and RISK_ML_WEIGHT must add up to 1")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
