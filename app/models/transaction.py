import enum
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from ipaddress import IPv4Address, IPv6Address
from typing import Any
from uuid import UUID


class TransactionStatus(enum.StrEnum):
    RECEIVED = "RECEIVED"
    APPROVED = "APPROVED"
    UNDER_REVIEW = "UNDER_REVIEW"
    FLAGGED = "FLAGGED"
    CONFIRMED_FRAUD = "CONFIRMED_FRAUD"  # an analyst confirmed it
    CLEARED = "CLEARED"  # an analyst found it legitimate


@dataclass(slots=True)
class Transaction:
    """A transaction row, with customer and merchant shown by their external ids."""

    id: int
    transaction_id: UUID
    idempotency_key: str
    request_hash: str
    customer_id: str
    merchant_id: str
    amount: Decimal
    currency: str
    device_id: str | None
    ip_address: IPv4Address | IPv6Address | None
    country: str | None
    status: TransactionStatus
    created_at: datetime

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "Transaction":
        return cls(**{**row, "status": TransactionStatus(row["status"])})
