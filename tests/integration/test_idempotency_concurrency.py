"""Concurrency tests: many threads hit the real database at the same moment.

Each thread borrows its own pooled connection and runs the real service, like a separate
API request would. A barrier releases them all at once to make the race as tight as
possible.
"""

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import psycopg

from app.core.exceptions import ConflictError
from app.db.database import get_pool
from app.schemas.transaction import TransactionCreate
from app.services.transaction_service import TransactionService

N = 100


def _body(**overrides) -> TransactionCreate:
    data = {
        "transaction_id": uuid.uuid4(),
        "customer_id": "RACE_CUSTOMER",
        "merchant_id": "RACE_MERCHANT",
        "amount": Decimal("100.00"),
    }
    data.update(overrides)
    return TransactionCreate(**data)


def _run_concurrently(fn, n: int = N) -> list:
    barrier = threading.Barrier(n)

    def worker(i: int):
        barrier.wait()  # everyone starts together
        try:
            with get_pool().connection() as conn:  # commits on success, like a request
                return fn(conn, i)
        except Exception as exc:  # collect errors instead of losing them in threads
            return exc

    with ThreadPoolExecutor(max_workers=n) as pool:
        return list(pool.map(worker, range(n)))


def _count(sql: str) -> int:
    with get_pool().connection() as conn:
        row = conn.execute(sql).fetchone()
        assert row is not None
        return int(row["n"])


def test_same_idempotency_key_from_100_threads_creates_exactly_one_row() -> None:
    body = _body()

    def submit(conn: psycopg.Connection, _: int):
        return TransactionService(conn).submit(body, idempotency_key="race-key", submitted_by=None)

    results = _run_concurrently(submit)

    errors = [r for r in results if isinstance(r, Exception)]
    assert errors == []
    assert sum(r.created for r in results) == 1  # exactly one request created it
    assert len({r.transaction.id for r in results}) == 1  # everyone got the same row
    assert _count("SELECT count(*) AS n FROM transactions") == 1


def test_same_key_with_different_bodies_never_creates_two_rows() -> None:
    # Every thread reuses one key but sends a different amount: one wins, the rest are
    # rejected as IDEMPOTENCY_KEY_REUSED.
    txn_id = uuid.uuid4()

    def submit(conn: psycopg.Connection, i: int):
        body = _body(transaction_id=txn_id, amount=Decimal(i + 1))
        return TransactionService(conn).submit(body, idempotency_key="shared", submitted_by=None)

    results = _run_concurrently(submit)

    created = [r for r in results if not isinstance(r, Exception) and r.created]
    rejected = [r for r in results if isinstance(r, ConflictError)]
    assert len(created) == 1
    assert len(rejected) == N - 1
    assert {e.code for e in rejected} == {"IDEMPOTENCY_KEY_REUSED"}
    assert _count("SELECT count(*) AS n FROM transactions") == 1


def test_new_customer_seen_by_100_threads_is_created_once() -> None:
    def submit(conn: psycopg.Connection, i: int):
        return TransactionService(conn).submit(
            _body(customer_id="BRAND_NEW"), idempotency_key=f"k-{i}", submitted_by=None
        )

    results = _run_concurrently(submit)

    assert [r for r in results if isinstance(r, Exception)] == []
    assert _count("SELECT count(*) AS n FROM transactions") == N
    assert _count("SELECT count(*) AS n FROM customers WHERE external_id = 'BRAND_NEW'") == 1
    assert _count("SELECT count(*) AS n FROM merchants") == 1
