from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.models.alert import AlertSeverity, AlertStatus, Resolution
from app.schemas.assessment import RiskResponse
from app.schemas.transaction import TransactionResponse


class AlertResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    transaction_id: UUID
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


class AlertDetailResponse(AlertResponse):
    """The alert with everything an analyst needs to decide."""

    transaction: TransactionResponse
    risk: RiskResponse | None


class AssignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignee_id: int | None = Field(
        default=None, description="Leave empty to claim it yourself. Only admins can pick others."
    )


class ResolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolution: Resolution
    notes: str = Field(min_length=3, max_length=2000, description="Why: kept in the audit log")


class AuditEntryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    actor_id: int | None = Field(description="None means the system did it")
    actor_email: str | None
    action: str
    entity_type: str
    entity_id: str
    changes: dict[str, Any]
    created_at: datetime
