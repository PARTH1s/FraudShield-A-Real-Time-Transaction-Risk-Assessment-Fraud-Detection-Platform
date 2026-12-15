import uuid

from fastapi.testclient import TestClient

from app.db.database import get_pool

URL = "/api/v1/transactions"


def _submit(client: TestClient, headers: dict, key: str | None = None, **overrides):
    body = {
        "transaction_id": str(uuid.uuid4()),
        "customer_id": "USER1",
        "merchant_id": "SHOP1",
        "amount": "100.00",
        "device_id": "PHONE",
        "country": "IN",
        **overrides,
    }
    key = key or str(uuid.uuid4())
    return client.post(URL, json=body, headers={**headers, "Idempotency-Key": key})


def test_submit_returns_explained_risk(client: TestClient, auth_header) -> None:
    headers = auth_header()
    assert _submit(client, headers).json()["risk"]["decision"] == "APPROVE"

    risk = _submit(client, headers, device_id="LAPTOP", country="US").json()["risk"]
    assert risk["risk_score"] == 35
    assert risk["risk_level"] == "MEDIUM"
    assert risk["decision"] == "REVIEW"
    assert risk["reasons"] == ["NEW_DEVICE", "NEW_COUNTRY"]
    assert [e["contribution"] for e in risk["explanations"]] == [15, 20]
    assert risk["degraded"] is False


def test_replay_returns_original_decision(client: TestClient, auth_header) -> None:
    headers = auth_header()
    _submit(client, headers)
    same = {"transaction_id": str(uuid.uuid4()), "device_id": "LAPTOP"}
    first = _submit(client, headers, key="k", **same)
    replay = _submit(client, headers, key="k", **same)
    assert (first.status_code, replay.status_code) == (201, 200)
    assert replay.json() == first.json()
    assert replay.json()["risk"]["reasons"] == ["NEW_DEVICE"]


def test_get_risk(client: TestClient, auth_header) -> None:
    headers = auth_header()
    created = _submit(client, headers).json()
    resp = client.get(f"{URL}/{created['transaction_id']}/risk", headers=headers)
    assert resp.status_code == 200
    assert resp.json() == created["risk"]


def test_get_risk_errors(client: TestClient, auth_header) -> None:
    url = f"{URL}/{uuid.uuid4()}/risk"
    assert client.get(url).status_code == 401
    assert client.get(url, headers=auth_header()).status_code == 404


def test_transaction_without_assessment(client: TestClient, auth_header) -> None:
    """Transactions stored before the fraud engine existed have no assessment."""
    headers = auth_header()
    txn_id = str(uuid.uuid4())
    _submit(client, headers, key="old", transaction_id=txn_id)
    with get_pool().connection() as conn:
        conn.execute("DELETE FROM fraud_assessments")

    assert client.get(f"{URL}/{txn_id}/risk", headers=headers).status_code == 404
    replay = _submit(client, headers, key="old", transaction_id=txn_id)
    assert replay.status_code == 200
    assert replay.json()["risk"] is None


def test_model_performance(client: TestClient, auth_header) -> None:
    headers = auth_header()
    _submit(client, headers)
    resp = client.get("/api/v1/analytics/model-performance", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["version"] == "1.0.0"
    assert body["metrics"]["test"]["model"]["pr_auc"] > 0
    [live] = body["live_decisions"]
    assert (live["decision"], live["count"]) == ("APPROVE", 1)
    assert isinstance(live["avg_ml_score"], float)


def test_submit_includes_model_score(client: TestClient, auth_header) -> None:
    risk = _submit(client, auth_header()).json()["risk"]
    assert risk["model_version"] == "1.0.0"
    assert 0 <= risk["ml_score"] <= 100
    assert risk["degraded"] is False
