from fastapi.testclient import TestClient


def test_liveness(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_readiness_checks_database_and_redis(client: TestClient) -> None:
    resp = client.get("/health/ready")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "checks": {"database": "ok", "redis": "ok"}}


def test_readiness_reports_redis_outage(client: TestClient, monkeypatch) -> None:
    class BrokenRedis:
        def ping(self) -> None:
            raise ConnectionError("redis down")

    monkeypatch.setattr("app.api.health.get_redis", lambda: BrokenRedis())

    resp = client.get("/health/ready")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["checks"] == {"database": "ok", "redis": "unavailable"}
