"""The investigation workflow: analysts claim alerts and record a verdict.

    OPEN --claim/assign--> IN_REVIEW --resolve--> RESOLVED

Every change locks the alert row first (SELECT ... FOR UPDATE), checks the rules, writes,
and records an audit entry, all in one transaction. Two analysts claiming the same alert at
the same moment are therefore handled one after the other: the first wins, the second gets
a 409.
"""

from dataclasses import dataclass
from typing import Any

from psycopg import Connection
from redis import Redis

from app.core.exceptions import ConflictError, NotFoundError, PermissionDeniedError
from app.db.redis import get_redis
from app.models.alert import Alert, AlertStatus, Resolution
from app.models.assessment import Assessment
from app.models.audit import AuditAction
from app.models.transaction import Transaction, TransactionStatus
from app.models.user import Role, User
from app.repositories.alert_repository import AlertFilters, AlertRepository
from app.repositories.assessment_repository import AssessmentRepository
from app.repositories.audit_repository import AuditRepository
from app.repositories.transaction_repository import TransactionRepository
from app.repositories.user_repository import UserRepository
from app.services.feature_service import FeatureService

STATUS_FOR_RESOLUTION = {
    Resolution.CONFIRMED_FRAUD: TransactionStatus.CONFIRMED_FRAUD,
    Resolution.FALSE_POSITIVE: TransactionStatus.CLEARED,
}


@dataclass(slots=True)
class AlertDetail:
    alert: Alert
    transaction: Transaction
    assessment: Assessment | None


class AlertService:
    def __init__(self, conn: Connection[dict[str, Any]], redis: Redis | None = None):
        self.conn = conn
        self.alerts = AlertRepository(conn)
        self.audit = AuditRepository(conn)
        self.transactions = TransactionRepository(conn)
        self.assessments = AssessmentRepository(conn)
        self.users = UserRepository(conn)
        self.features = FeatureService(conn, redis if redis is not None else get_redis())

    def list(self, filters: AlertFilters, *, page: int, size: int) -> tuple[list[Alert], bool]:
        rows = self.alerts.list(filters, offset=(page - 1) * size, limit=size + 1)
        return rows[:size], len(rows) > size

    def detail(self, alert_id: int) -> AlertDetail:
        return self._detail(self._get(alert_id))

    def assign(self, alert_id: int, actor: User, assignee_id: int | None) -> AlertDetail:
        assignee_id = assignee_id or actor.id
        if actor.role is not Role.ADMIN and assignee_id != actor.id:
            raise PermissionDeniedError("Analysts can only assign alerts to themselves")

        alert = self._get(alert_id, for_update=True)
        if alert.status is AlertStatus.RESOLVED:
            raise ConflictError("This alert is already resolved", code="ALERT_RESOLVED")
        if alert.assigned_to == assignee_id:
            self.conn.rollback()
            return self._detail(alert)  # already theirs: nothing to do (safe to retry)
        if alert.status is AlertStatus.IN_REVIEW and actor.role is not Role.ADMIN:
            raise ConflictError(
                "Another analyst is already working on this alert", code="ALERT_ALREADY_ASSIGNED"
            )
        assignee = self.users.get_by_id(assignee_id)
        if assignee is None or not assignee.is_active:
            raise NotFoundError("Assignee not found")

        before = alert.snapshot()
        self.alerts.assign(alert_id, assignee_id)
        after = self._get(alert_id)
        self.audit.record(
            actor,
            AuditAction.ALERT_ASSIGNED,
            "alert",
            alert_id,
            {"before": before, "after": after.snapshot()},
        )
        self.conn.commit()
        return self._detail(after)

    def resolve(
        self, alert_id: int, actor: User, resolution: Resolution, notes: str
    ) -> AlertDetail:
        alert = self._get(alert_id, for_update=True)
        if alert.status is AlertStatus.RESOLVED:
            raise ConflictError("This alert is already resolved", code="ALERT_RESOLVED")
        if alert.status is AlertStatus.OPEN:
            raise ConflictError("Claim the alert before resolving it", code="ALERT_NOT_CLAIMED")
        if alert.assigned_to != actor.id and actor.role is not Role.ADMIN:
            raise PermissionDeniedError("Only the assigned analyst (or an admin) can resolve this")

        txn = self.transactions.get_by_id(alert.transaction_pk)
        assert txn is not None
        new_status = STATUS_FOR_RESOLUTION[resolution]

        before = alert.snapshot()
        self.alerts.resolve(alert_id, resolution=resolution, notes=notes, user_id=actor.id)
        self.transactions.update_status(txn.id, new_status)
        after = self._get(alert_id)
        self.audit.record(
            actor,
            AuditAction.ALERT_RESOLVED,
            "alert",
            alert_id,
            {
                "before": before,
                "after": after.snapshot(),
                "notes": notes,
                "transaction": {
                    "id": str(txn.transaction_id),
                    "status_before": txn.status.value,
                    "status_after": new_status.value,
                },
            },
        )
        self.conn.commit()

        # The verdict changes what counts as this customer's normal behaviour (a cleared
        # device becomes known, a confirmed one is dropped), so reload them from PostgreSQL.
        self.features.forget_customer(alert.customer_pk, alert.currency)
        return self._detail(after)

    def _get(self, alert_id: int, *, for_update: bool = False) -> Alert:
        alert = self.alerts.get(alert_id, for_update=for_update)
        if alert is None:
            raise NotFoundError("Alert not found")
        return alert

    def _detail(self, alert: Alert) -> AlertDetail:
        txn = self.transactions.get_by_id(alert.transaction_pk)
        assert txn is not None
        return AlertDetail(alert, txn, self.assessments.get_by_transaction(alert.transaction_pk))
