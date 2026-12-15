"""Training/serving parity.

Real transactions go through the live code path (service -> Redis -> PostgreSQL). Then the
same rows go through the pandas training pipeline. Every feature must come out the same,
otherwise the model would be trained on numbers the API never produces.
"""

import uuid
from decimal import Decimal

import pandas as pd

from app.db.database import get_pool
from app.ml.preprocessing import point_in_time_features
from app.schemas.transaction import TransactionCreate
from app.services.transaction_service import TransactionService

COLUMNS = [
    "txn_count_1m",
    "txn_count_5m",
    "txn_count_1h",
    "history_count_30d",
    "avg_amount_30d",
    "max_amount_30d",
    "is_new_device",
    "is_new_country",
]


def submit(customer: str, amount: str, device: str | None, country: str | None, currency="INR"):
    body = TransactionCreate(
        transaction_id=uuid.uuid4(),
        customer_id=customer,
        merchant_id="M1",
        amount=Decimal(amount),
        currency=currency,
        device_id=device,
        country=country,
    )
    with get_pool().connection() as conn:
        TransactionService(conn).submit(body, idempotency_key=str(uuid.uuid4()), submitted_by=None)


def test_training_features_match_live_features() -> None:
    # A mix of everything: history building up, a burst, new devices and countries,
    # a missing device, a second currency and a second customer.
    for i in range(12):
        submit("A", f"{100 + i * 7}.25", "PHONE", "IN")
    submit("A", "900.10", "LAPTOP", "IN")
    submit("A", "120.40", None, None)
    submit("A", "55.00", "PHONE", "US", currency="USD")
    submit("A", "130.00", "PHONE", "SG")
    for i in range(3):
        submit("B", f"{2000 + i}.50", "B-PHONE", "IN")
    submit("B", "8000.00", "B-TABLET", "AE")

    with get_pool().connection() as conn:
        live = pd.DataFrame(
            conn.execute(
                """
                SELECT t.id, c.external_id AS customer_id, t.amount, t.currency, t.device_id,
                       t.country, t.created_at, t.status, f.*
                FROM transactions t
                JOIN customers c ON c.id = t.customer_id
                JOIN transaction_features f ON f.transaction_id = t.id
                ORDER BY t.id
                """
            ).fetchall()
        )

    assert "FLAGGED" not in set(live["status"])  # flagged rows are the documented exception
    raw = live[["customer_id", "amount", "currency", "device_id", "country", "created_at"]]
    trained = point_in_time_features(raw)

    for col in COLUMNS:
        expected = [None if pd.isna(v) else float(v) for v in live[col]]
        got = [None if pd.isna(v) else float(v) for v in trained[col]]
        assert got == expected, col
