import uuid

from fastapi.testclient import TestClient

from app.db.database import get_pool
from app.models.user import Role

TXNS = "/api/v1/transactions"
ALERTS = "/api/v1/alerts"


def _submit(client: TestClient, headers: dict, **overrides) -> dict:
    body = {
        "transaction_id": str(uuid.uuid4()),
        "customer_id": "USER1",
        "merchant_id": "SHOP1",
        "amount": "100.00",
        "device_id": "PHONE",
        "country": "IN",
        **overrides,
    }
    resp = client.post(TXNS, json=body, headers={**headers, "Idempotency-Key": str(uuid.uuid4())})
    assert resp.status_code == 201, resp.text
    return resp.json()


def _review(client: TestClient, headers: dict, customer: str = "USER1") -> dict:
    """New device + new country = 35 points = REVIEW (MEDIUM alert)."""
    _submit(client, headers, customer_id=customer)
    txn = _submit(client, headers, customer_id=customer, device_id="LAPTOP", country="US")
    assert txn["risk"]["decision"] == "REVIEW"
    return txn


def _flag(client: TestClient, headers: dict, customer: str = "USER2") -> dict:
    """10 normal payments, then a 10x payment from a new phone abroad = 85 = FLAG."""
    for _ in range(10):
        _submit(client, headers, customer_id=customer)
    txn = _submit(
        client, headers, customer_id=customer, amount="1000.00", device_id="NEWPHONE", country="US"
    )
    assert txn["risk"]["decision"] == "FLAG"
    return txn


def _alert_for(client: TestClient, headers: dict, txn: dict) -> dict:
    items = client.get(ALERTS, headers=headers).json()["items"]
    [alert] = [a for a in items if a["transaction_id"] == txn["transaction_id"]]
    return alert


def _claim(client: TestClient, headers: dict, alert_id: int, **body):
    return client.post(f"{ALERTS}/{alert_id}/assign", json=body or None, headers=headers)


def _resolve(client: TestClient, headers: dict, alert_id: int, resolution: str):
    return client.post(
        f"{ALERTS}/{alert_id}/resolve",
        json={"resolution": resolution, "notes": "checked with the customer"},
        headers=headers,
    )


def test_review_and_flag_create_alerts_high_first(client: TestClient, auth_header) -> None:
    headers = auth_header()
    _submit(client, headers, customer_id="QUIET")  # APPROVE: no alert
    review = _review(client, headers)
    flag = _flag(client, headers)

    items = client.get(ALERTS, headers=headers).json()["items"]
    assert [(a["transaction_id"], a["severity"], a["status"]) for a in items] == [
        (flag["transaction_id"], "HIGH", "OPEN"),
        (review["transaction_id"], "MEDIUM", "OPEN"),
    ]
    with get_pool().connection() as conn:
        pending = conn.execute(
            "SELECT count(*) AS n FROM outbox_events WHERE processed_at IS NULL"
        ).fetchone()
    assert pending["n"] == 0
    assert all(a["notified_at"] for a in items)  # no webhook set: logged and marked sent


def test_alert_detail_has_transaction_and_risk(client: TestClient, auth_header) -> None:
    headers = auth_header()
    alert = _alert_for(client, headers, _review(client, headers))
    detail = client.get(f"{ALERTS}/{alert['id']}", headers=headers).json()
    assert detail["transaction"]["device_id"] == "LAPTOP"
    assert detail["risk"]["reasons"] == ["NEW_DEVICE", "NEW_COUNTRY"]
    assert client.get(f"{ALERTS}/999999", headers=headers).status_code == 404


def test_claim_then_confirm_fraud(client: TestClient, auth_header) -> None:
    analyst = auth_header()
    txn = _review(client, analyst)
    alert = _alert_for(client, analyst, txn)

    claimed = _claim(client, analyst, alert["id"])
    assert claimed.status_code == 200
    assert claimed.json()["status"] == "IN_REVIEW"
    assert _claim(client, analyst, alert["id"]).status_code == 200  # retry is harmless

    resolved = _resolve(client, analyst, alert["id"], "CONFIRMED_FRAUD").json()
    assert resolved["status"] == "RESOLVED"
    assert resolved["resolution"] == "CONFIRMED_FRAUD"
    assert resolved["transaction"]["status"] == "CONFIRMED_FRAUD"

    # The confirmed device no longer counts as known for this customer.
    again = _submit(client, analyst, device_id="LAPTOP")
    assert "NEW_DEVICE" in again["risk"]["reasons"]


def test_false_positive_clears_and_teaches_the_device(client: TestClient, auth_header) -> None:
    analyst = auth_header()
    txn = _flag(client, analyst)
    alert = _alert_for(client, analyst, txn)
    _claim(client, analyst, alert["id"])
    resolved = _resolve(client, analyst, alert["id"], "FALSE_POSITIVE").json()
    assert resolved["transaction"]["status"] == "CLEARED"

    # It was the customer's real new phone, so it's known from now on.
    again = _submit(client, analyst, customer_id="USER2", device_id="NEWPHONE", country="US")
    assert "NEW_DEVICE" not in again["risk"]["reasons"]
    assert "NEW_COUNTRY" not in again["risk"]["reasons"]


def test_workflow_rules(client: TestClient, auth_header) -> None:
    alice = auth_header(email="alice@example.com")
    bob = auth_header(email="bob@example.com")
    admin = auth_header(Role.ADMIN)
    alert_id = _alert_for(client, alice, _review(client, alice))["id"]
    me = client.get("/api/v1/auth/me", headers=bob).json()

    resp = _resolve(client, alice, alert_id, "FALSE_POSITIVE")
    assert (resp.status_code, resp.json()["error"]["code"]) == (409, "ALERT_NOT_CLAIMED")

    resp = _claim(client, alice, alert_id, assignee_id=me["id"])
    assert resp.status_code == 403  # analysts can't assign to someone else

    assert _claim(client, alice, alert_id).status_code == 200
    resp = _claim(client, bob, alert_id)
    assert (resp.status_code, resp.json()["error"]["code"]) == (409, "ALERT_ALREADY_ASSIGNED")
    assert _resolve(client, bob, alert_id, "FALSE_POSITIVE").status_code == 403

    # An admin can hand it over.
    resp = _claim(client, admin, alert_id, assignee_id=me["id"])
    assert resp.json()["assigned_to"] == me["id"]
    mine = client.get(ALERTS, params={"mine": True}, headers=bob).json()["items"]
    assert [a["id"] for a in mine] == [alert_id]

    assert _resolve(client, bob, alert_id, "FALSE_POSITIVE").status_code == 200
    resp = _resolve(client, bob, alert_id, "CONFIRMED_FRAUD")
    assert (resp.status_code, resp.json()["error"]["code"]) == (409, "ALERT_RESOLVED")
    assert _claim(client, admin, alert_id).status_code == 409


def test_audit_trail(client: TestClient, auth_header) -> None:
    analyst = auth_header()
    admin = auth_header(Role.ADMIN)
    alert_id = _alert_for(client, analyst, _review(client, analyst))["id"]
    _claim(client, analyst, alert_id)
    _resolve(client, analyst, alert_id, "CONFIRMED_FRAUD")

    assert client.get("/api/v1/audit-logs", headers=analyst).status_code == 403
    entries = client.get(
        "/api/v1/audit-logs",
        params={"entity_type": "alert", "entity_id": str(alert_id)},
        headers=admin,
    ).json()["items"]
    assert [e["action"] for e in entries] == ["ALERT_RESOLVED", "ALERT_ASSIGNED", "ALERT_CREATED"]
    resolved, assigned, created = entries
    assert created["actor_id"] is None  # made by the worker
    assert assigned["actor_email"] == "analyst@example.com"
    assert assigned["changes"]["before"]["status"] == "OPEN"
    assert resolved["changes"]["after"]["resolution"] == "CONFIRMED_FRAUD"
    assert resolved["changes"]["transaction"]["status_after"] == "CONFIRMED_FRAUD"
    assert resolved["changes"]["notes"] == "checked with the customer"


def test_filter_alerts_by_transaction(client: TestClient, auth_header) -> None:
    headers = auth_header()
    _review(client, headers, customer="A")
    wanted = _review(client, headers, customer="B")

    resp = client.get(ALERTS, headers=headers, params={"transaction_id": wanted["transaction_id"]})
    assert [a["transaction_id"] for a in resp.json()["items"]] == [wanted["transaction_id"]]

    resp = client.get(ALERTS, headers=headers, params={"transaction_id": str(uuid.uuid4())})
    assert resp.json()["items"] == []
