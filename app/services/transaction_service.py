import hashlib
import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from psycopg import Connection

from app.core.exceptions import ConflictError, NotFoundError
from app.models.transaction import Transaction
from app.repositories.party_repository import CustomerRepository, MerchantRepository
from app.repositories.transaction_repository import TransactionFilters, TransactionRepository
from app.schemas.transaction import TransactionCreate


@dataclass(slots=True)
class SubmitResult:
    transaction: Transaction
    created: bool  # False means this was a replay of an earlier identical request


def request_fingerprint(body: TransactionCreate) -> str:
    """SHA-256 of the normalized request body.

    Stored with the idempotency key, so we can tell "the same request sent again" (safe to
    replay) apart from "a different request reusing the key" (a client bug, rejected).
    """
    canonical = json.dumps(body.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


class TransactionService:
    def __init__(self, conn: Connection[dict[str, Any]]):
        self.conn = conn
        self.transactions = TransactionRepository(conn)
        self.customers = CustomerRepository(conn)
        self.merchants = MerchantRepository(conn)

    def submit(
        self, body: TransactionCreate, *, idempotency_key: str, submitted_by: int | None
    ) -> SubmitResult:
        fingerprint = request_fingerprint(body)

        # 1. Fast path for retries: if we've seen this key, answer from the database
        #    without writing anything.
        existing = self.transactions.get_by_idempotency_key(idempotency_key)
        if existing:
            return self._replay(existing, fingerprint)

        # 2. Insert. The unique constraints, not the check above, are what guarantee no
        #    duplicates when many identical requests arrive at the same moment.
        with self.conn.transaction():
            new_id = self.transactions.insert_if_new(
                transaction_id=body.transaction_id,
                idempotency_key=idempotency_key,
                request_hash=fingerprint,
                customer_pk=self.customers.get_or_create(body.customer_id),
                merchant_pk=self.merchants.get_or_create(body.merchant_id),
                submitted_by=submitted_by,
                amount=body.amount,
                currency=body.currency,
                device_id=body.device_id,
                ip_address=str(body.ip_address) if body.ip_address else None,
                country=body.country,
            )

        if new_id is not None:
            created = self.transactions.get_by_id(new_id)
            assert created is not None
            return SubmitResult(created, created=True)

        # 3. The insert did nothing, so we lost a race or hit a unique column. Find out which.
        existing = self.transactions.get_by_idempotency_key(idempotency_key)
        if existing:
            return self._replay(existing, fingerprint)
        raise ConflictError(
            "A transaction with this transaction_id already exists under a different "
            "Idempotency-Key",
            code="DUPLICATE_TRANSACTION",
        )

    def get(self, transaction_id: UUID) -> Transaction:
        txn = self.transactions.get_by_transaction_id(transaction_id)
        if txn is None:
            raise NotFoundError("Transaction not found")
        return txn

    def list(self, filters: TransactionFilters, *, page: int, size: int) -> tuple[list, bool]:
        # Fetch one extra row to know if there is a next page, without a COUNT(*).
        rows = self.transactions.list(filters, offset=(page - 1) * size, limit=size + 1)
        return rows[:size], len(rows) > size

    @staticmethod
    def _replay(existing: Transaction, fingerprint: str) -> SubmitResult:
        if existing.request_hash != fingerprint:
            raise ConflictError(
                "This Idempotency-Key was already used for a different request",
                code="IDEMPOTENCY_KEY_REUSED",
            )
        return SubmitResult(existing, created=False)
