import enum
from dataclasses import dataclass
from datetime import datetime
from typing import Any


class AuditAction(enum.StrEnum):
    ALERT_CREATED = "ALERT_CREATED"
    ALERT_ASSIGNED = "ALERT_ASSIGNED"
    ALERT_RESOLVED = "ALERT_RESOLVED"
    USER_ROLE_CHANGED = "USER_ROLE_CHANGED"


@dataclass(slots=True)
class AuditEntry:
    id: int
    actor_id: int | None  # None = the system (a worker or a script)
    actor_email: str | None
    action: str
    entity_type: str
    entity_id: str
    changes: dict[str, Any]
    created_at: datetime
