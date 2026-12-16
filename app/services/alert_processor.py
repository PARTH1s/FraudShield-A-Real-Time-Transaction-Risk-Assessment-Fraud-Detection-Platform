"""Background work for alerts, run by Celery workers (or inline in tests).

Every step is safe to run more than once, because a task can be delivered twice (a worker
crashes after doing the work but before acknowledging it):

- an event is locked with SKIP LOCKED and marked processed in the same transaction that
  creates the alert, and the alert itself is unique per transaction;
- a notification is marked sent only after the webhook accepted it, so a crash means it
  is sent again (receivers de-duplicate on event_id), never lost.
"""

import logging
from typing import Any

from app.core.config import Settings, get_settings
from app.db.database import get_pool
from app.models.alert import AlertSeverity
from app.models.audit import AuditAction
from app.repositories.alert_repository import AlertRepository
from app.repositories.assessment_repository import AssessmentRepository
from app.repositories.audit_repository import AuditRepository
from app.repositories.outbox_repository import ALERT_REQUESTED, OutboxRepository
from app.repositories.transaction_repository import TransactionRepository
from app.schemas.assessment import RiskResponse
from app.services.notifier import WebhookNotifier

logger = logging.getLogger(__name__)

RELAY_BATCH = 500


class AlertProcessor:
    def __init__(self, settings: Settings | None = None, notifier: WebhookNotifier | None = None):
        self.settings = settings or get_settings()
        self.notifier = notifier or WebhookNotifier(self.settings)

    def process_event(self, event_id: int) -> int | None:
        """Turn an outbox event into an alert. Returns the new alert's id, if one was made."""
        with get_pool().connection() as conn:
            outbox = OutboxRepository(conn)
            event = outbox.claim(event_id)
            if event is None:
                return None  # already processed, or another worker has it right now
            if event["event_type"] != ALERT_REQUESTED:
                raise ValueError(f"Unknown event type {event['event_type']!r}")
            try:
                payload = event["payload"]
                alert_id = AlertRepository(conn).create_if_new(
                    event["aggregate_id"], AlertSeverity(payload["severity"])
                )
                if alert_id is not None:
                    AuditRepository(conn).record(
                        None,
                        AuditAction.ALERT_CREATED,
                        "alert",
                        alert_id,
                        {"transaction_id": payload["transaction_id"], **payload},
                    )
                outbox.mark_processed(event_id)
                conn.commit()
                return alert_id
            except Exception as exc:
                conn.rollback()
                outbox.record_failure(event_id, repr(exc))
                conn.commit()
                raise

    def notify(self, alert_id: int) -> bool:
        """Send the alert's notification. True if sent now, False if it already was."""
        with get_pool().connection() as conn:
            alerts = AlertRepository(conn)
            if not alerts.start_notify_attempt(alert_id):
                return False
            conn.commit()  # count the attempt even if sending fails
            payload = self._payload(conn, alert_id)

        # No database connection is held while waiting for the webhook.
        self.notifier.send(payload)

        with get_pool().connection() as conn:
            AlertRepository(conn).mark_notified(alert_id)
        return True

    def stale_work(self) -> tuple[list[int], list[int]]:
        """Events and notifications that should have happened by now but didn't."""
        s = self.settings
        with get_pool().connection() as conn:
            events = OutboxRepository(conn).stale_ids(
                older_than_seconds=s.outbox_stale_after_seconds,
                max_attempts=s.outbox_max_attempts,
                limit=RELAY_BATCH,
            )
            alerts = AlertRepository(conn).unnotified_ids(
                older_than_seconds=s.outbox_stale_after_seconds,
                max_attempts=s.alert_notify_max_attempts,
                limit=RELAY_BATCH,
            )
        return events, alerts

    @staticmethod
    def _payload(conn: Any, alert_id: int) -> dict[str, Any]:
        alert = AlertRepository(conn).get(alert_id)
        assert alert is not None
        txn = TransactionRepository(conn).get_by_id(alert.transaction_pk)
        assessment = AssessmentRepository(conn).get_by_transaction(alert.transaction_pk)
        assert txn is not None and assessment is not None
        risk = RiskResponse.from_assessment(assessment)
        return {
            "event_id": f"alert-{alert.id}",
            "alert_id": alert.id,
            "severity": alert.severity.value,
            "transaction_id": alert.transaction_id,
            "customer_id": txn.customer_id,
            "amount": str(txn.amount),
            "currency": txn.currency,
            "risk_score": risk.risk_score,
            "decision": risk.decision.value,
            "reasons": risk.reasons,
            "created_at": alert.created_at.isoformat(),
        }
