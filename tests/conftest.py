"""Test setup.

Tests run against a real PostgreSQL + Redis (the ones from docker-compose), using a
separate `<db>_test` database and Redis DB 15 so dev data is never touched.

    docker compose up -d postgres redis
    pytest
"""

import os

# Must happen before anything imports app settings (they are cached at import time).
os.environ.setdefault(
    "TEST_DATABASE_URL",
    "postgresql://frauduser:change-me@127.0.0.1:5433/fraudshield_test",
)
os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
os.environ.setdefault("TEST_REDIS_URL", "redis://127.0.0.1:6379/15")
os.environ["REDIS_URL"] = os.environ["TEST_REDIS_URL"]
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-that-is-long-enough")
# Most tests check rule behaviour, so by default the model is scored and stored but adds 0
# to the final score. Tests of the blend build their own settings.
os.environ.setdefault("RISK_RULE_WEIGHT", "1.0")
os.environ.setdefault("RISK_ML_WEIGHT", "0.0")
# Run Celery tasks inline, so a submitted REVIEW/FLAG transaction has its alert right away.
os.environ.setdefault("CELERY_TASK_ALWAYS_EAGER", "true")
os.environ.pop("ALERT_WEBHOOK_URL", None)

from collections.abc import Callable, Iterator  # noqa: E402

import psycopg  # noqa: E402
import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from psycopg import sql  # noqa: E402
from psycopg.conninfo import conninfo_to_dict, make_conninfo  # noqa: E402

from app.db.database import close_pool, get_pool  # noqa: E402
from app.db.redis import get_redis, redis_breaker  # noqa: E402
from app.main import app  # noqa: E402
from app.models.user import Role  # noqa: E402
from app.schemas.auth import RegisterRequest  # noqa: E402
from app.services.auth_service import AuthService  # noqa: E402

DATABASE_URL = os.environ["DATABASE_URL"]


def _create_test_database(url: str) -> None:
    dbname = conninfo_to_dict(url)["dbname"]
    with psycopg.connect(make_conninfo(url, dbname="postgres"), autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (dbname,)).fetchone()
        if not exists:
            # Identifiers can't be bound parameters, so quote them safely with sql.Identifier.
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))


@pytest.fixture(scope="session", autouse=True)
def _database() -> Iterator[None]:
    _create_test_database(DATABASE_URL)

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", DATABASE_URL)
    command.downgrade(cfg, "base")  # proves downgrade works...
    command.upgrade(cfg, "head")  # ...and that the migrations apply cleanly
    yield
    close_pool()


@pytest.fixture(autouse=True)
def _clean_tables() -> Iterator[None]:
    yield
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        conn.execute(
            "TRUNCATE TABLE transactions, customers, merchants, users, audit_logs, outbox_events "
            "RESTART IDENTITY CASCADE"
        )


@pytest.fixture(autouse=True)
def _clean_redis() -> Iterator[None]:
    yield
    get_redis().flushdb()  # only the test database (TEST_REDIS_URL, db 15)
    redis_breaker.reset()


@pytest.fixture
def db() -> Iterator[psycopg.Connection]:
    """A pooled connection for repository-level tests (committed on exit, like a request)."""
    with get_pool().connection() as conn:
        yield conn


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
        with get_pool().connection() as conn:
            AuthService(conn).register(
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
