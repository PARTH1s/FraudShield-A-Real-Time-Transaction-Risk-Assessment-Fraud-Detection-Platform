"""Behaviour when every database connection is busy (found by the load test)."""

from collections.abc import Iterator

from fastapi.testclient import TestClient
from psycopg_pool import PoolTimeout

from app.db.database import get_db
from app.main import app


def _exhausted_pool() -> Iterator[None]:
    raise PoolTimeout("couldn't get a connection after 5.00 sec")
    yield  # pragma: no cover - makes this a generator dependency, like get_db


def test_exhausted_pool_returns_503_with_retry_after(client: TestClient) -> None:
    app.dependency_overrides[get_db] = _exhausted_pool
    try:
        resp = client.post(
            "/api/v1/auth/login", json={"email": "a@example.com", "password": "whatever-123"}
        )
    finally:
        app.dependency_overrides.pop(get_db)

    assert resp.status_code == 503
    assert resp.headers["Retry-After"] == "1"
    assert resp.json()["error"]["code"] == "SERVICE_BUSY"
