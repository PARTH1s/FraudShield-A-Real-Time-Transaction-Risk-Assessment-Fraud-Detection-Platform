"""SQL for `outbox_events`: decisions that still need background work.

An event is inserted in the same database transaction as the decision it describes, so it
exists if and only if the decision was committed. Workers then process it at least once.
"""

from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb

ALERT_REQUESTED = "ALERT_REQUESTED"


class OutboxRepository:
    def __init__(self, conn: Connection[dict[str, Any]]):
        self.conn = conn

    def add(self, event_type: str, aggregate_id: int, payload: dict[str, Any]) -> int:
        row = self.conn.execute(
            """
            INSERT INTO outbox_events (event_type, aggregate_id, payload)
            VALUES (%(type)s, %(aggregate_id)s, %(payload)s)
            RETURNING id
            """,
            {"type": event_type, "aggregate_id": aggregate_id, "payload": Jsonb(payload)},
        ).fetchone()
        assert row is not None
        return int(row["id"])

    def claim(self, event_id: int) -> dict[str, Any] | None:
        """Lock one unprocessed event for this transaction.

        SKIP LOCKED: if another worker already holds it, return None instead of waiting, so
        the same event is never worked on twice at the same time.
        """
        return self.conn.execute(
            """
            SELECT id, event_type, aggregate_id, payload, attempts
            FROM outbox_events
            WHERE id = %(id)s AND processed_at IS NULL
            FOR UPDATE SKIP LOCKED
            """,
            {"id": event_id},
        ).fetchone()

    def mark_processed(self, event_id: int) -> None:
        self.conn.execute(
            "UPDATE outbox_events SET processed_at = NOW(), attempts = attempts + 1 "
            "WHERE id = %(id)s",
            {"id": event_id},
        )

    def record_failure(self, event_id: int, error: str) -> None:
        self.conn.execute(
            "UPDATE outbox_events SET attempts = attempts + 1, last_error = %(error)s "
            "WHERE id = %(id)s AND processed_at IS NULL",
            {"id": event_id, "error": error[:2000]},
        )

    def stale_ids(self, *, older_than_seconds: int, max_attempts: int, limit: int) -> list[int]:
        """Events nobody processed in time (broker was down, or a worker crashed)."""
        rows = self.conn.execute(
            """
            SELECT id FROM outbox_events
            WHERE processed_at IS NULL
              AND created_at < NOW() - make_interval(secs => %(age)s)
              AND attempts < %(max_attempts)s
            ORDER BY created_at
            LIMIT %(limit)s
            """,
            {"age": older_than_seconds, "max_attempts": max_attempts, "limit": limit},
        ).fetchall()
        return [int(r["id"]) for r in rows]
