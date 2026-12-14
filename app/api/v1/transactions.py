from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Response, status

from app.api.dependencies import CurrentUser, DbConn
from app.models.transaction import TransactionStatus
from app.repositories.transaction_repository import TransactionFilters
from app.schemas.assessment import RiskResponse
from app.schemas.transaction import (
    Page,
    TransactionCreate,
    TransactionResponse,
    TransactionSubmitResponse,
)
from app.services.transaction_service import TransactionService

router = APIRouter(prefix="/transactions", tags=["transactions"])

IdempotencyKey = Annotated[
    str,
    Header(
        alias="Idempotency-Key",
        min_length=1,
        max_length=255,
        description="Unique key per payment attempt. Retrying with the same key and body "
        "returns the original transaction instead of creating a new one.",
    ),
]
PageNo = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=100)]


@router.post(
    "",
    response_model=TransactionSubmitResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"description": "Replay: this Idempotency-Key was already processed"},
        409: {"description": "Idempotency-Key reused with a different body, or duplicate id"},
    },
)
def submit_transaction(
    body: TransactionCreate,
    idempotency_key: IdempotencyKey,
    response: Response,
    user: CurrentUser,
    db: DbConn,
) -> TransactionSubmitResponse:
    """Submit a transaction and get its risk decision. Safe to retry with the same key."""
    result = TransactionService(db).submit(
        body, idempotency_key=idempotency_key, submitted_by=user.id
    )
    if not result.created:
        response.status_code = status.HTTP_200_OK
        response.headers["Idempotent-Replayed"] = "true"
    return TransactionSubmitResponse(
        **TransactionResponse.model_validate(result.transaction).model_dump(),
        risk=RiskResponse.from_assessment(result.assessment) if result.assessment else None,
    )


@router.get("", response_model=Page[TransactionResponse])
def list_transactions(
    _: CurrentUser,
    db: DbConn,
    page: PageNo = 1,
    size: PageSize = 20,
    status_: Annotated[TransactionStatus | None, Query(alias="status")] = None,
    customer_id: str | None = None,
    merchant_id: str | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
) -> Page[TransactionResponse]:
    """List transactions, newest first, with optional filters."""
    filters = TransactionFilters(
        status=status_,
        customer_id=customer_id,
        merchant_id=merchant_id,
        created_from=created_from,
        created_to=created_to,
    )
    items, has_more = TransactionService(db).list(filters, page=page, size=size)
    return Page[TransactionResponse](
        items=[TransactionResponse.model_validate(t) for t in items],
        page=page,
        size=size,
        has_more=has_more,
    )


@router.get("/customer/{customer_id}", response_model=Page[TransactionResponse])
def customer_history(
    customer_id: str,
    _: CurrentUser,
    db: DbConn,
    page: PageNo = 1,
    size: PageSize = 20,
) -> Page[TransactionResponse]:
    """A customer's transactions, newest first."""
    items, has_more = TransactionService(db).list(
        TransactionFilters(customer_id=customer_id), page=page, size=size
    )
    return Page[TransactionResponse](
        items=[TransactionResponse.model_validate(t) for t in items],
        page=page,
        size=size,
        has_more=has_more,
    )


@router.get("/{transaction_id}", response_model=TransactionResponse)
def get_transaction(transaction_id: UUID, _: CurrentUser, db: DbConn) -> TransactionResponse:
    return TransactionResponse.model_validate(TransactionService(db).get(transaction_id))


@router.get("/{transaction_id}/risk", response_model=RiskResponse)
def get_transaction_risk(transaction_id: UUID, _: CurrentUser, db: DbConn) -> RiskResponse:
    """The stored risk assessment: score, decision, and which rules triggered and why."""
    return RiskResponse.from_assessment(TransactionService(db).get_risk(transaction_id))
