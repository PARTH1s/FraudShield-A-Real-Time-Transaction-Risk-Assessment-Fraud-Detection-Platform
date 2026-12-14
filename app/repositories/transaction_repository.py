"""All SQL for the `transactions` table.

Same rules as every repository: hand-written SQL, bound parameters only, no commits.
Dynamic filters are built with `psycopg.sql` from fixed fragments. User input only ever
goes into bound parameters, never into the SQL text.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from psycopg import Connection, sql

from app.models.transaction import Transaction, TransactionStatus

# Columns returned for a transaction, with customer and merchant shown by external id.
_SELECT = sql.SQL(
    """
    SELECT t.id, t.transaction_id, t.idempotency_key, t.request_hash,
           c.external_id AS customer_id, m.external_id AS merchant_id,
           t.amount, t.currency, t.device_id, t.ip_address, t.country,
           t.status, t.created_at
    FROM transactions t
    JOIN customers c ON c.id = t.customer_id
    JOIN merchants m ON m.id = t.merchant_id
    """
)


@dataclass(slots=True)
class TransactionFilters:
    status: TransactionStatus | None = None
    customer_id: str | None = None  # external id
    merchant_id: str | None = None  # external id
    created_from: datetime | None = None
    created_to: datetime | None = None


class TransactionRepository:
    def __init__(self, conn: Connection[dict[str, Any]]):
        self.conn = conn

    def insert_if_new(
        self,
        *,
        transaction_id: UUID,
        idempotency_key: str,
        request_hash: str,
        customer_pk: int,
        merchant_pk: int,
        submitted_by: int | None,
        amount: Decimal,
        currency: str,
        device_id: str | None,
        ip_address: str | None,
        country: str | None,
    ) -> int | None:
        """Insert the transaction and return its id, or return None if it already exists.

        `ON CONFLICT DO NOTHING` (without naming a constraint) skips the insert if *either*
        unique column already exists: `idempotency_key` or `transaction_id`. Under
        concurrency, a second insert with the same key waits for the first to commit and
        then does nothing, so there is never a duplicate row.
        """
        row = self.conn.execute(
            """
            INSERT INTO transactions (
                transaction_id, idempotency_key, request_hash,
                customer_id, merchant_id, submitted_by,
                amount, currency, device_id, ip_address, country
            )
            VALUES (
                %(transaction_id)s, %(idempotency_key)s, %(request_hash)s,
                %(customer_pk)s, %(merchant_pk)s, %(submitted_by)s,
                %(amount)s, %(currency)s, %(device_id)s, %(ip_address)s, %(country)s
            )
            ON CONFLICT DO NOTHING
            RETURNING id
            """,
            {
                "transaction_id": transaction_id,
                "idempotency_key": idempotency_key,
                "request_hash": request_hash,
                "customer_pk": customer_pk,
                "merchant_pk": merchant_pk,
                "submitted_by": submitted_by,
                "amount": amount,
                "currency": currency,
                "device_id": device_id,
                "ip_address": ip_address,
                "country": country,
            },
        ).fetchone()
        return int(row["id"]) if row else None

    def update_status(self, pk: int, status: TransactionStatus) -> None:
        self.conn.execute(
            "UPDATE transactions SET status = %(status)s WHERE id = %(id)s",
            {"id": pk, "status": status.value},
        )

    def get_by_id(self, pk: int) -> Transaction | None:
        return self._one(sql.SQL("WHERE t.id = %(v)s"), pk)

    def get_by_transaction_id(self, transaction_id: UUID) -> Transaction | None:
        return self._one(sql.SQL("WHERE t.transaction_id = %(v)s"), transaction_id)

    def get_by_idempotency_key(self, key: str) -> Transaction | None:
        return self._one(sql.SQL("WHERE t.idempotency_key = %(v)s"), key)

    def list(self, filters: TransactionFilters, *, offset: int, limit: int) -> list[Transaction]:
        """Newest first. Each filter adds a fixed SQL fragment; values are bound parameters."""
        conditions: list[sql.Composable] = []
        params: dict[str, Any] = {"limit": limit, "offset": offset}

        if filters.status is not None:
            conditions.append(sql.SQL("t.status = %(status)s"))
            params["status"] = filters.status.value
        if filters.customer_id is not None:
            conditions.append(sql.SQL("c.external_id = %(customer_id)s"))
            params["customer_id"] = filters.customer_id
        if filters.merchant_id is not None:
            conditions.append(sql.SQL("m.external_id = %(merchant_id)s"))
            params["merchant_id"] = filters.merchant_id
        if filters.created_from is not None:
            conditions.append(sql.SQL("t.created_at >= %(created_from)s"))
            params["created_from"] = filters.created_from
        if filters.created_to is not None:
            conditions.append(sql.SQL("t.created_at < %(created_to)s"))
            params["created_to"] = filters.created_to

        where = sql.SQL("WHERE ") + sql.SQL(" AND ").join(conditions) if conditions else sql.SQL("")
        query = sql.SQL("{select} {where} ORDER BY t.created_at DESC, t.id DESC {page}").format(
            select=_SELECT,
            where=where,
            page=sql.SQL("LIMIT %(limit)s OFFSET %(offset)s"),
        )
        rows = self.conn.execute(query, params).fetchall()
        return [Transaction.from_row(r) for r in rows]

    def _one(self, where: sql.Composable, value: Any) -> Transaction | None:
        query = sql.SQL("{select} {where}").format(select=_SELECT, where=where)
        row = self.conn.execute(query, {"v": value}).fetchone()
        return Transaction.from_row(row) if row else None
