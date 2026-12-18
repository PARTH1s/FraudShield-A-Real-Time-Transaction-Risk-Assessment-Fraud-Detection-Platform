from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.api.dependencies import CurrentUser, DbConn, require_roles
from app.models.alert import AlertSeverity, AlertStatus
from app.models.audit import AuditAction
from app.models.user import Role, User
from app.repositories.alert_repository import AlertFilters
from app.repositories.audit_repository import AuditFilters, AuditRepository
from app.schemas.alert import (
    AlertDetailResponse,
    AlertResponse,
    AssignRequest,
    AuditEntryResponse,
    ResolveRequest,
)
from app.schemas.assessment import RiskResponse
from app.schemas.transaction import Page, TransactionResponse
from app.services.alert_service import AlertDetail, AlertService

router = APIRouter(tags=["investigations"])

PageNo = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=100)]
AdminUser = Annotated[User, Depends(require_roles(Role.ADMIN))]

ERRORS = {
    403: {"description": "Not allowed for your role or not your alert"},
    404: {"description": "Alert not found"},
    409: {"description": "The alert is in the wrong state (resolved, not claimed, taken)"},
}


def _detail(d: AlertDetail) -> AlertDetailResponse:
    return AlertDetailResponse(
        **AlertResponse.model_validate(d.alert).model_dump(),
        transaction=TransactionResponse.model_validate(d.transaction),
        risk=RiskResponse.from_assessment(d.assessment) if d.assessment else None,
    )


@router.get("/alerts", response_model=Page[AlertResponse])
def list_alerts(
    user: CurrentUser,
    db: DbConn,
    page: PageNo = 1,
    size: PageSize = 20,
    status: AlertStatus | None = None,
    severity: AlertSeverity | None = None,
    mine: Annotated[bool, Query(description="Only alerts assigned to me")] = False,
    transaction_id: Annotated[UUID | None, Query(description="The alert for one payment")] = None,
) -> Page[AlertResponse]:
    """The review queue: HIGH severity first, then oldest first."""
    filters = AlertFilters(
        status=status,
        severity=severity,
        assigned_to=user.id if mine else None,
        transaction_id=transaction_id,
    )
    items, has_more = AlertService(db).list(filters, page=page, size=size)
    return Page[AlertResponse](
        items=[AlertResponse.model_validate(a) for a in items],
        page=page,
        size=size,
        has_more=has_more,
    )


@router.get("/alerts/{alert_id}", response_model=AlertDetailResponse, responses=ERRORS)
def get_alert(alert_id: int, _: CurrentUser, db: DbConn) -> AlertDetailResponse:
    return _detail(AlertService(db).detail(alert_id))


@router.post("/alerts/{alert_id}/assign", response_model=AlertDetailResponse, responses=ERRORS)
def assign_alert(
    alert_id: int, user: CurrentUser, db: DbConn, body: AssignRequest | None = None
) -> AlertDetailResponse:
    """Claim an open alert (analysts), or assign it to anyone (admins). Safe to retry."""
    assignee = body.assignee_id if body else None
    return _detail(AlertService(db).assign(alert_id, user, assignee))


@router.post("/alerts/{alert_id}/resolve", response_model=AlertDetailResponse, responses=ERRORS)
def resolve_alert(
    alert_id: int, body: ResolveRequest, user: CurrentUser, db: DbConn
) -> AlertDetailResponse:
    """Record the verdict. It also updates the transaction (CONFIRMED_FRAUD or CLEARED)."""
    return _detail(AlertService(db).resolve(alert_id, user, body.resolution, body.notes))


@router.get("/audit-logs", response_model=Page[AuditEntryResponse])
def list_audit_logs(
    _: AdminUser,
    db: DbConn,
    page: PageNo = 1,
    size: PageSize = 50,
    entity_type: str | None = None,
    entity_id: str | None = None,
    actor_id: int | None = None,
    action: AuditAction | None = None,
) -> Page[AuditEntryResponse]:
    """Admin only. Newest first. Entries can never be edited or deleted."""
    filters = AuditFilters(
        entity_type=entity_type,
        entity_id=entity_id,
        actor_id=actor_id,
        action=action.value if action else None,
    )
    rows = AuditRepository(db).list(filters, offset=(page - 1) * size, limit=size + 1)
    return Page[AuditEntryResponse](
        items=[AuditEntryResponse.model_validate(r) for r in rows[:size]],
        page=page,
        size=size,
        has_more=len(rows) > size,
    )
