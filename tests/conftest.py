"""Test setup.

Tests run against a real PostgreSQL + Redis (the ones from docker-compose), using a
separate `<db>_test` database and Redis DB 15 so dev data is never touched.

    docker compose up -d postgres redis
    pytest
"""

import os

from sqlalchemy.engine import make_url

# Must happen before anything imports app settings (they are cached at import time).
os.environ.setdefault(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://frauduser:change-me@127.0.0.1:5433/fraudshield_test",
)
os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
os.environ.setdefault("TEST_REDIS_URL", "redis://127.0.0.1:6379/15")
os.environ["REDIS_URL"] = os.environ["TEST_REDIS_URL"]
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-that-is-long-enough")

from collections.abc import Callable, Iterator  # noqa: E402

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from app.db.database import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models.user import Role  # noqa: E402
from app.schemas.auth import RegisterRequest  # noqa: E402
from app.services.auth_service import AuthService  # noqa: E402


def _create_test_database(url: str) -> None:
    target = make_url(url)
    admin_engine = create_engine(target.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        exists = conn.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :name"),
            {"name": target.database},
        )
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{target.database}"'))
    admin_engine.dispose()


@pytest.fixture(scope="session", autouse=True)
def _database() -> Iterator[None]:
    url = os.environ["DATABASE_URL"]
    _create_test_database(url)

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")  # also proves the migrations apply cleanly
    yield
    engine.dispose()


@pytest.fixture(autouse=True)
def _clean_tables() -> Iterator[None]:
    yield
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE TABLE users RESTART IDENTITY CASCADE"))


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


@pytest.fixture
def make_user() -> Callable[..., dict]:
    """Create a user directly in the DB and return its login details."""

    def _make(
        email: str = "analyst@example.com",
        password: str = "correct-horse-battery",
        role: Role = Role.ANALYST,
    ) -> dict:
        with SessionLocal() as db:
            AuthService(db).register(
                RegisterRequest(email=email, full_name="Test User", password=password), role=role
            )
        return {"email": email, "password": password}

    return _make


@pytest.fixture
def auth_header(client: TestClient, make_user: Callable[..., dict]) -> Callable[..., dict]:
    """Return an Authorization header for a freshly created user with the given role."""

    def _header(role: Role = Role.ANALYST, email: str | None = None) -> dict[str, str]:
        creds = make_user(email=email or f"{role.value.lower()}@example.com", role=role)
        resp = client.post("/api/v1/auth/login", json=creds)
        assert resp.status_code == 200, resp.text
        return {"Authorization": f"Bearer {resp.json()['access_token']}"}

    return _header
