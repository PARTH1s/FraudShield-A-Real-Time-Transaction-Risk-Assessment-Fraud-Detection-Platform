from datetime import datetime
from decimal import Decimal
from typing import Annotated, Generic, TypeVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, IPvAnyAddress, field_validator

from app.models.transaction import TransactionStatus
from app.schemas.assessment import RiskResponse

ExternalId = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_\-.:]+$")]


class TransactionCreate(BaseModel):
    """A transaction as submitted by a payment client."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "transaction_id": "c1209e21-3d85-4bc9-9fa1-17b62a2d1001",
                    "customer_id": "USER501",
                    "merchant_id": "MERCHANT101",
                    "amount": "85000.00",
                    "currency": "INR",
                    "device_id": "DEVICE501",
                    "ip_address": "103.21.45.10",
                    "country": "IN",
                }
            ]
        },
    )

    transaction_id: UUID
    customer_id: ExternalId
    merchant_id: ExternalId
    # Money is a Decimal, never a float. Max 12 digits before the point (NUMERIC(14,2)).
    amount: Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2)]
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] = "INR"
    device_id: Annotated[str | None, Field(min_length=1, max_length=100)] = None
    ip_address: IPvAnyAddress | None = None
    country: Annotated[str | None, Field(pattern=r"^[A-Z]{2}$")] = None

    @field_validator("currency", "country", mode="before")
    @classmethod
    def _uppercase(cls, v: object) -> object:
        return v.upper() if isinstance(v, str) else v

    @field_validator("amount")
    @classmethod
    def _two_decimal_places(cls, v: Decimal) -> Decimal:
        # So that 85000, 85000.0 and 85000.00 are the same request (same idempotency hash).
        return v.quantize(Decimal("0.01"))


class TransactionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    transaction_id: UUID
    customer_id: str
    merchant_id: str
    amount: Decimal  # serialized as a string, e.g. "85000.00", to keep exact precision
    currency: str
    device_id: str | None
    ip_address: IPvAnyAddress | None
    country: str | None
    status: TransactionStatus
    created_at: datetime


class TransactionSubmitResponse(TransactionResponse):
    """The transaction together with its risk decision."""

    risk: RiskResponse | None


T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    items: list[T]
    page: int
    size: int
    has_more: bool
