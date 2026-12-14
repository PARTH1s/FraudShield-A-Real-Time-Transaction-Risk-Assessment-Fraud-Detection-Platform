import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

URL = "/api/v1/transactions"


def _body(**overrides: Any) -> dict[str, Any]:
    body = {
        "transaction_id": str(uuid.uuid4()),
        "customer_id": "USER501",
        "merchant_id": "MERCHANT101",
        "amount": 85000,
        "currency": "INR",
        "device_id": "DEVICE501",
        "ip_address": "103.21.45.10",
        "country": "IN",
    }
    body.update(overrides)
    return body


@pytest.fixture
def headers(auth_header) -> dict[str, str]:
    return auth_header()


def _submit(client: TestClient, headers: dict, body: dict, key: str | None = None):
    return client.post(
        URL, json=body, headers={**headers, "Idempotency-Key": key or str(uuid.uuid4())}
    )


# --- submit -------------------------------------------------------------------------------


def test_submit_creates_transaction(client: TestClient, headers) -> None:
    body = _body()
    resp = _submit(client, headers, body)
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["transaction_id"] == body["transaction_id"]
    assert data["customer_id"] == "USER501"
    assert data["merchant_id"] == "MERCHANT101"
    assert data["amount"] == "85000.00"  # exact decimal, as a string
    assert data["ip_address"] == "103.21.45.10"
    assert data["status"] == "APPROVED"  # first payment: nothing suspicious
    assert "Idempotent-Replayed" not in resp.headers


def test_submit_requires_auth(client: TestClient) -> None:
    resp = client.post(URL, json=_body(), headers={"Idempotency-Key": "k1"})
    assert resp.status_code == 401


def test_submit_requires_idempotency_key(client: TestClient, headers) -> None:
    assert client.post(URL, json=_body(), headers=headers).status_code == 422


def test_lowercase_currency_and_country_are_normalized(client: TestClient, headers) -> None:
    resp = _submit(client, headers, _body(currency="inr", country="in"))
    assert resp.status_code == 201
    assert (resp.json()["currency"], resp.json()["country"]) == ("INR", "IN")


@pytest.mark.parametrize(
    "overrides",
    [
        {"amount": 0},
        {"amount": -10},
        {"amount": "10.001"},  # more than 2 decimal places
        {"amount": "1e13"},  # too large for NUMERIC(14,2)
        {"currency": "RUPEE"},
        {"country": "IND"},
        {"ip_address": "999.1.1.1"},
        {"transaction_id": "not-a-uuid"},
        {"customer_id": ""},
        {"customer_id": "has spaces"},
        {"unexpected_field": 1},
    ],
)
def test_invalid_input_is_rejected(client: TestClient, headers, overrides) -> None:
    assert _submit(client, headers, _body(**overrides)).status_code == 422


# --- idempotency --------------------------------------------------------------------------


def test_same_key_same_body_replays_original(client: TestClient, headers) -> None:
    body = _body()
    first = _submit(client, headers, body, key="pay-123")
    second = _submit(client, headers, body, key="pay-123")

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.headers["Idempotent-Replayed"] == "true"
    assert second.json() == first.json()

    listed = client.get(URL, headers=headers).json()
    assert len(listed["items"]) == 1


def test_equivalent_amount_formats_count_as_same_request(client: TestClient, headers) -> None:
    body = _body(amount=500)
    assert _submit(client, headers, body, key="k").status_code == 201
    assert _submit(client, headers, {**body, "amount": "500.00"}, key="k").status_code == 200


def test_same_key_different_body_is_conflict(client: TestClient, headers) -> None:
    body = _body()
    assert _submit(client, headers, body, key="pay-123").status_code == 201

    resp = _submit(client, headers, {**body, "amount": 1}, key="pay-123")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_same_transaction_id_different_key_is_conflict(client: TestClient, headers) -> None:
    body = _body()
    assert _submit(client, headers, body, key="key-a").status_code == 201

    resp = _submit(client, headers, body, key="key-b")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "DUPLICATE_TRANSACTION"


# --- read ---------------------------------------------------------------------------------


def test_get_transaction(client: TestClient, headers) -> None:
    body = _body()
    _submit(client, headers, body)
    resp = client.get(f"{URL}/{body['transaction_id']}", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["transaction_id"] == body["transaction_id"]


def test_get_unknown_transaction_is_404(client: TestClient, headers) -> None:
    resp = client.get(f"{URL}/{uuid.uuid4()}", headers=headers)
    assert resp.status_code == 404


def test_list_pagination_newest_first(client: TestClient, headers) -> None:
    ids = [_submit(client, headers, _body()).json()["transaction_id"] for _ in range(5)]

    page1 = client.get(URL, params={"size": 2}, headers=headers).json()
    page3 = client.get(URL, params={"size": 2, "page": 3}, headers=headers).json()

    assert [t["transaction_id"] for t in page1["items"]] == ids[::-1][:2]
    assert page1["has_more"] is True
    assert [t["transaction_id"] for t in page3["items"]] == ids[::-1][4:]
    assert page3["has_more"] is False


def test_list_filters(client: TestClient, headers) -> None:
    _submit(client, headers, _body(customer_id="ALICE", merchant_id="SHOP1"))
    _submit(client, headers, _body(customer_id="ALICE", merchant_id="SHOP2"))
    _submit(client, headers, _body(customer_id="BOB", merchant_id="SHOP1"))

    def count(**params: str) -> int:
        return len(client.get(URL, params=params, headers=headers).json()["items"])

    assert count() == 3
    assert count(customer_id="ALICE") == 2
    assert count(merchant_id="SHOP1") == 2
    assert count(customer_id="ALICE", merchant_id="SHOP1") == 1
    assert count(status="APPROVED") == 3
    assert count(status="FLAGGED") == 0
    assert count(created_from="2100-01-01T00:00:00Z") == 0


def test_list_rejects_unknown_status(client: TestClient, headers) -> None:
    assert client.get(URL, params={"status": "NOPE"}, headers=headers).status_code == 422


def test_customer_history(client: TestClient, headers) -> None:
    _submit(client, headers, _body(customer_id="ALICE"))
    _submit(client, headers, _body(customer_id="BOB"))
    _submit(client, headers, _body(customer_id="ALICE"))

    resp = client.get(f"{URL}/customer/ALICE", headers=headers)
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 2
    assert {t["customer_id"] for t in items} == {"ALICE"}


def test_reads_require_auth(client: TestClient) -> None:
    assert client.get(URL).status_code == 401
    assert client.get(f"{URL}/{uuid.uuid4()}").status_code == 401
