"""SQL for `fraud_alerts`."""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from psycopg import Connection, sql

from app.models.alert import Alert, AlertSeverity, AlertStatus, Resolution

_SELECT = sql.SQL(
    """
    SELECT a.id, a.transaction_id AS transaction_pk, t.transaction_id,
           t.customer_id AS customer_pk, t.currency,
           a.severity, a.status, a.assigned_to, a.resolution, a.resolution_notes,
           a.resolved_by, a.resolved_at, a.notified_at, a.created_at, a.updated_at
    FROM fraud_alerts a
    JOIN transactions t ON t.id = a.transaction_id
    """
)


@dataclass(slots=True)
class AlertFilters:
    status: AlertStatus | None = None
    severity: AlertSeverity | None = None
    assigned_to: int | None = None
    transaction_id: UUID | None = None  # the client's id, not our primary key


class AlertRepository:
    def __init__(self, conn: Connection[dict[str, Any]]):
        self.conn = conn

    def create_if_new(self, transaction_pk: int, severity: AlertSeverity) -> int | None:
        """One alert per transaction, however many times the event is processed."""
        row = self.conn.execute(
            """
            INSERT INTO fraud_alerts (transaction_id, severity)
            VALUES (%(transaction_pk)s, %(severity)s)
            ON CONFLICT (transaction_id) DO NOTHING
            RETURNING id
            """,
            {"transaction_pk": transaction_pk, "severity": severity.value},
        ).fetchone()
        return int(row["id"]) if row else None

    def get(self, alert_id: int, *, for_update: bool = False) -> Alert | None:
        """With `for_update`, lock the alert row until commit: concurrent changes to the same
        alert then happen one after another, and each sees the result of the one before."""
        query = sql.SQL("{select} WHERE a.id = %(id)s {lock}").format(
            select=_SELECT, lock=sql.SQL("FOR UPDATE OF a") if for_update else sql.SQL("")
        )
        row = self.conn.execute(query, {"id": alert_id}).fetchone()
        return Alert.from_row(row) if row else None

    def get_by_transaction(self, transaction_pk: int) -> Alert | None:
        row = self.conn.execute(
            sql.SQL("{select} WHERE a.transaction_id = %(pk)s").format(select=_SELECT),
            {"pk": transaction_pk},
        ).fetchone()
        return Alert.from_row(row) if row else None

    def assign(self, alert_id: int, user_id: int) -> None:
        self.conn.execute(
            """
            UPDATE fraud_alerts
            SET assigned_to = %(user_id)s, status = 'IN_REVIEW', updated_at = NOW()
            WHERE id = %(id)s
            """,
            {"id": alert_id, "user_id": user_id},
        )

    def resolve(self, alert_id: int, *, resolution: Resolution, notes: str, user_id: int) -> None:
        self.conn.execute(
            """
            UPDATE fraud_alerts
            SET status = 'RESOLVED', resolution = %(resolution)s, resolution_notes = %(notes)s,
                resolved_by = %(user_id)s, resolved_at = NOW(), updated_at = NOW()
            WHERE id = %(id)s
            """,
            {"id": alert_id, "resolution": resolution.value, "notes": notes, "user_id": user_id},
        )

    # --- notifications --------------------------------------------------------------------

    def start_notify_attempt(self, alert_id: int) -> bool:
        """Count an attempt; False if the alert was already notified."""
        row = self.conn.execute(
            """
            UPDATE fraud_alerts SET notify_attempts = notify_attempts + 1
            WHERE id = %(id)s AND notified_at IS NULL
            RETURNING id
            """,
            {"id": alert_id},
        ).fetchone()
        return row is not None

    def mark_notified(self, alert_id: int) -> None:
        self.conn.execute(
            "UPDATE fraud_alerts SET notified_at = NOW() WHERE id = %(id)s AND notified_at IS NULL",
            {"id": alert_id},
        )

    def unnotified_ids(
        self, *, older_than_seconds: int, max_attempts: int, limit: int
    ) -> list[int]:
        rows = self.conn.execute(
            """
            SELECT id FROM fraud_alerts
            WHERE notified_at IS NULL
              AND created_at < NOW() - make_interval(secs => %(age)s)
              AND notify_attempts < %(max_attempts)s
            ORDER BY created_at
            LIMIT %(limit)s
            """,
            {"age": older_than_seconds, "max_attempts": max_attempts, "limit": limit},
        ).fetchall()
        return [int(r["id"]) for r in rows]

    def list(self, filters: AlertFilters, *, offset: int, limit: int) -> list[Alert]:
        """The review queue: HIGH before MEDIUM, oldest first within a severity."""
        conditions: list[sql.Composable] = []
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if filters.status is not None:
            conditions.append(sql.SQL("a.status = %(status)s"))
            params["status"] = filters.status.value
        if filters.severity is not None:
            conditions.append(sql.SQL("a.severity = %(severity)s"))
            params["severity"] = filters.severity.value
        if filters.assigned_to is not None:
            conditions.append(sql.SQL("a.assigned_to = %(assigned_to)s"))
            params["assigned_to"] = filters.assigned_to
        if filters.transaction_id is not None:
            conditions.append(sql.SQL("t.transaction_id = %(transaction_id)s"))
            params["transaction_id"] = filters.transaction_id
        where = sql.SQL("WHERE ") + sql.SQL(" AND ").join(conditions) if conditions else sql.SQL("")
        query = sql.SQL(
            "{select} {where} ORDER BY (a.severity = 'HIGH') DESC, a.created_at, a.id "
            "LIMIT %(limit)s OFFSET %(offset)s"
        ).format(select=_SELECT, where=where)
        return [Alert.from_row(r) for r in self.conn.execute(query, params).fetchall()]
