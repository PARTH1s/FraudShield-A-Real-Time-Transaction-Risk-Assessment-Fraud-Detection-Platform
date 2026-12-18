import pytest
from pydantic import ValidationError

from app.core.config import Settings

GOOD = {
    "jwt_secret_key": "a-real-secret-that-is-long-enough",
    "database_url": "postgresql://app:s3cret@db/app",
}


def test_production_accepts_real_secrets() -> None:
    assert Settings(app_env="production", **GOOD).app_env == "production"


@pytest.mark.parametrize(
    "example",
    [
        {"jwt_secret_key": "change-me-to-a-long-random-string"},
        {"database_url": "postgresql://frauduser:change-me@postgres:5432/fraudshield"},
    ],
)
def test_production_refuses_example_secrets(example: dict[str, str]) -> None:
    with pytest.raises(ValidationError, match="env.example"):
        Settings(app_env="production", **{**GOOD, **example})
    Settings(app_env="development", **{**GOOD, **example})  # fine locally
