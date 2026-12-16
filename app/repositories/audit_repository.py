"""SQL for `audit_logs`. Insert and read only: the database rejects UPDATE and DELETE."""

from dataclasses import dataclass
from typing import Any

from psycopg import Connection, sql
from psycopg.types.json import Jsonb

from app.models.audit import AuditAction, AuditEntry
from app.models.user import User


@dataclass(slots=True)
class AuditFilters:
    entity_type: str | None = None
    entity_id: str | None = None
    actor_id: int | None = None
    action: str | None = None


class AuditRepository:
    def __init__(self, conn: Connection[dict[str, Any]]):
        self.conn = conn

    def record(
        self,
        actor: User | None,
        action: AuditAction,
        entity_type: str,
        entity_id: int | str,
        changes: dict[str, Any] | None = None,
    ) -> None:
        """Call inside the same transaction as the change, so both commit or neither does."""
        self.conn.execute(
            """
            INSERT INTO audit_logs (actor_id, actor_email, action, entity_type, entity_id, changes)
            VALUES (%(actor_id)s, %(actor_email)s, %(action)s, %(entity_type)s, %(entity_id)s,
                    %(changes)s)
            """,
            {
                "actor_id": actor.id if actor else None,
                "actor_email": actor.email if actor else None,
                "action": action.value,
                "entity_type": entity_type,
                "entity_id": str(entity_id),
                "changes": Jsonb(changes or {}),
            },
        )

    def list(self, filters: AuditFilters, *, offset: int, limit: int) -> list[AuditEntry]:
        conditions: list[sql.Composable] = []
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        for column in ("entity_type", "entity_id", "actor_id", "action"):
            value = getattr(filters, column)
            if value is not None:
                conditions.append(
                    sql.SQL("{} = {}").format(sql.Identifier(column), sql.Placeholder(column))
                )
                params[column] = value
        where = sql.SQL("WHERE ") + sql.SQL(" AND ").join(conditions) if conditions else sql.SQL("")
        query = sql.SQL(
            """
            SELECT id, actor_id, actor_email, action, entity_type, entity_id, changes, created_at
            FROM audit_logs {where}
            ORDER BY created_at DESC, id DESC
            LIMIT %(limit)s OFFSET %(offset)s
            """
        ).format(where=where)
        return [AuditEntry(**r) for r in self.conn.execute(query, params).fetchall()]
