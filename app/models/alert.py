import enum
from dataclasses import dataclass
from datetime import datetime
from typing import Any


class AlertSeverity(enum.StrEnum):
    MEDIUM = "MEDIUM"  # decision REVIEW
    HIGH = "HIGH"  # decision FLAG


class AlertStatus(enum.StrEnum):
    OPEN = "OPEN"  # waiting for an analyst
    IN_REVIEW = "IN_REVIEW"  # an analyst has claimed it
    RESOLVED = "RESOLVED"


class Resolution(enum.StrEnum):
    CONFIRMED_FRAUD = "CONFIRMED_FRAUD"
    FALSE_POSITIVE = "FALSE_POSITIVE"


@dataclass(slots=True)
class Alert:
    id: int
    transaction_pk: int
    transaction_id: str  # public UUID, as text
    customer_pk: int
    currency: str
    severity: AlertSeverity
    status: AlertStatus
    assigned_to: int | None
    resolution: Resolution | None
    resolution_notes: str | None
    resolved_by: int | None
    resolved_at: datetime | None
    notified_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "Alert":
        return cls(
            **{
                **row,
                "transaction_id": str(row["transaction_id"]),
                "severity": AlertSeverity(row["severity"]),
                "status": AlertStatus(row["status"]),
                "resolution": Resolution(row["resolution"]) if row["resolution"] else None,
            }
        )

    def snapshot(self) -> dict[str, Any]:
        """The fields an audit entry records before and after a change."""
        return {
            "status": self.status.value,
            "assigned_to": self.assigned_to,
            "resolution": self.resolution.value if self.resolution else None,
        }
