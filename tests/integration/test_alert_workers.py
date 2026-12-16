import hashlib
import hmac
import json
import threading
import uuid
from decimal import Decimal

import httpx
import psycopg
import pytest

from app.core.config import Settings, get_settings
from app.core.exceptions import ConflictError
from app.db.database import get_pool
from app.models.alert import AlertStatus
from app.models.user import Role
from app.repositories.alert_repository import AlertRepository
from app.repositories.outbox_repository import OutboxRepository
from app.repositories.user_repository import UserRepository
from app.schemas.transaction import TransactionCreate
from app.services.alert_processor import AlertProcessor
from app.services.alert_service import AlertService
from app.services.notifier import NotificationError, WebhookNotifier
from app.services.transaction_service import TransactionService
from app.workers import dispatch, tasks


def submit(device: str = "PHONE", country: str = "IN", customer: str = "C1") -> None:
    body = TransactionCreate(
        transaction_id=uuid.uuid4(),
        customer_id=customer,
        merchant_id="M1",
        amount=Decimal("100.00"),
        device_id=device,
        country=country,
    )
    with get_pool().connection() as conn:
        TransactionService(conn).submit(body, idempotency_key=str(uuid.uuid4()), submitted_by=None)


def review_transaction() -> None:
    submit()
    submit(device="LAPTOP", country="US")  # REVIEW


def query(sql: str, params: dict | None = None) -> list[dict]:
    with get_pool().connection() as conn:
        cur = conn.execute(sql, params or {})
        return cur.fetchall() if cur.description else []


def only_event_id() -> int:
    [row] = query("SELECT id FROM outbox_events")
    return row["id"]


def only_alert_id() -> int:
    [row] = query("SELECT id FROM fraud_alerts")
    return row["id"]


@pytest.fixture
def broker_down(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_args, **_kwargs):
        raise ConnectionError("broker unreachable")

    monkeypatch.setattr(tasks.process_event, "delay", fail)
    monkeypatch.setattr(dispatch.get_settings(), "celery_task_always_eager", False)


def test_broker_outage_delays_but_never_loses_an_alert(broker_down) -> None:
    review_transaction()  # the request still succeeds
    assert query("SELECT id FROM fraud_alerts") == []
    assert query("SELECT processed_at FROM outbox_events") == [{"processed_at": None}]

    # The relay only touches events older than OUTBOX_STALE_AFTER_SECONDS.
    assert tasks.relay() == {"events": 0, "notifications": 0}
    query("UPDATE outbox_events SET created_at = NOW() - interval '10 minutes'")
    AlertProcessor().process_event(only_event_id())  # what the relayed task runs
    assert len(query("SELECT id FROM fraud_alerts")) == 1


def test_relay_requeues_stale_events(monkeypatch: pytest.MonkeyPatch, broker_down) -> None:
    review_transaction()
    query("UPDATE outbox_events SET created_at = NOW() - interval '10 minutes'")
    monkeypatch.undo()  # broker is back
    assert tasks.relay() == {"events": 1, "notifications": 0}
    assert len(query("SELECT id FROM fraud_alerts")) == 1
    assert query("SELECT processed_at IS NOT NULL AS done FROM outbox_events") == [{"done": True}]


def test_processing_twice_makes_one_alert() -> None:
    review_transaction()
    event_id = only_event_id()
    query("UPDATE outbox_events SET processed_at = NULL")  # pretend it was delivered again
    assert AlertProcessor().process_event(event_id) is None  # alert already exists
    assert AlertProcessor().process_event(event_id) is None  # and now the event is done
    assert len(query("SELECT id FROM fraud_alerts")) == 1
    created = query("SELECT id FROM audit_logs WHERE action = 'ALERT_CREATED'")
    assert len(created) == 1


def test_locked_event_is_skipped_not_waited_for(broker_down) -> None:
    review_transaction()
    event_id = only_event_id()
    with psycopg.connect(get_settings().database_url) as other:
        assert OutboxRepository(other).claim(event_id) is not None  # holds the row lock
        assert AlertProcessor().process_event(event_id) is None  # returns at once
    assert AlertProcessor().process_event(event_id) is not None


def test_failed_processing_is_recorded(monkeypatch: pytest.MonkeyPatch, broker_down) -> None:
    review_transaction()

    def boom(*_):
        raise RuntimeError("disk full")

    monkeypatch.setattr(AlertRepository, "create_if_new", boom)
    with pytest.raises(RuntimeError):
        AlertProcessor().process_event(only_event_id())
    [event] = query("SELECT attempts, last_error, processed_at FROM outbox_events")
    assert event["attempts"] == 1
    assert "disk full" in event["last_error"]
    assert event["processed_at"] is None


def test_only_one_of_many_concurrent_claims_wins() -> None:
    review_transaction()
    alert_id = only_alert_id()
    with get_pool().connection() as conn:
        analysts = [
            UserRepository(conn).create(
                email=f"a{i}@example.com", full_name="A", hashed_password="x", role=Role.ANALYST
            )
            for i in range(10)
        ]

    barrier = threading.Barrier(len(analysts))
    won, lost, errors = [], [], []

    def claim(user) -> None:
        barrier.wait()
        try:
            with get_pool().connection() as conn:
                AlertService(conn).assign(alert_id, user, None)
            won.append(user.id)
        except ConflictError:
            lost.append(user.id)
        except Exception as exc:  # pragma: no cover - would be a bug
            errors.append(exc)

    threads = [threading.Thread(target=claim, args=(u,)) for u in analysts]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    assert (len(won), len(lost)) == (1, 9)
    [row] = query("SELECT status, assigned_to FROM fraud_alerts")
    assert row == {"status": AlertStatus.IN_REVIEW.value, "assigned_to": won[0]}
    assigned = query("SELECT id FROM audit_logs WHERE action = 'ALERT_ASSIGNED'")
    assert len(assigned) == 1


def test_audit_log_is_append_only() -> None:
    review_transaction()
    for statement in ("UPDATE audit_logs SET action = 'X'", "DELETE FROM audit_logs"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="append-only"):
            query(statement)


# --- notifications --------------------------------------------------------------------------

SECRET = "webhook-secret"


def webhook_processor(handler) -> AlertProcessor:
    settings = Settings(
        alert_webhook_url="https://hooks.example.test/fraud", alert_webhook_secret=SECRET
    )
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return AlertProcessor(settings, WebhookNotifier(settings, client))


def unsent_alert() -> int:
    review_transaction()
    query("UPDATE fraud_alerts SET notified_at = NULL, notify_attempts = 0")
    return only_alert_id()


def test_webhook_is_signed_and_sent_once() -> None:
    alert_id = unsent_alert()
    received: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        received.append(request)
        return httpx.Response(204)

    processor = webhook_processor(handler)
    assert processor.notify(alert_id) is True
    assert processor.notify(alert_id) is False  # already sent

    [request] = received
    body = request.content
    payload = json.loads(body)
    assert payload["event_id"] == f"alert-{alert_id}"
    assert payload["severity"] == "MEDIUM"
    assert payload["reasons"] == ["NEW_DEVICE", "NEW_COUNTRY"]

    parts = dict(p.split("=", 1) for p in request.headers["X-FraudShield-Signature"].split(","))
    expected = hmac.new(
        SECRET.encode(), f"{parts['t']}.".encode() + body, hashlib.sha256
    ).hexdigest()
    assert hmac.compare_digest(parts["v1"], expected)
    assert query("SELECT notified_at IS NOT NULL AS sent FROM fraud_alerts") == [{"sent": True}]


def test_failed_webhook_is_retried_later() -> None:
    alert_id = unsent_alert()
    processor = webhook_processor(lambda _req: httpx.Response(503))
    with pytest.raises(NotificationError, match="503"):
        processor.notify(alert_id)
    [row] = query("SELECT notified_at, notify_attempts FROM fraud_alerts")
    assert row == {"notified_at": None, "notify_attempts": 1}

    query("UPDATE fraud_alerts SET created_at = NOW() - interval '10 minutes'")
    assert AlertProcessor().stale_work() == ([], [alert_id])

    query(
        "UPDATE fraud_alerts SET notify_attempts = %(n)s",
        {"n": get_settings().alert_notify_max_attempts},
    )
    assert AlertProcessor().stale_work() == ([], [])  # gives up after the last attempt
