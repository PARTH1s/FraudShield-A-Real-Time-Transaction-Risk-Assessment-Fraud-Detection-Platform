"""SQL that computes customer behaviour from the `transactions` table.

Used to fill the Redis cache, and directly when Redis is unavailable. Every query is
bounded by customer and time, so it uses the index on (customer_id, created_at DESC).

FLAGGED and CONFIRMED_FRAUD transactions are left out of "normal behaviour": a fraudster's
device or amounts must not become trusted just because they were seen once.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from psycopg import Connection

from app.models.assessment import Features

KNOWN_WINDOW = timedelta(days=90)
BASELINE_WINDOW = timedelta(days=30)


@dataclass(slots=True, frozen=True)
class Velocity:
    count_1m: int
    count_5m: int
    count_1h: int


@dataclass(slots=True, frozen=True)
class Baseline:
    count: int
    avg: Decimal | None
    max: Decimal | None


@dataclass(slots=True, frozen=True)
class KnownPlaces:
    devices: list[str]
    countries: list[str]


class FeatureRepository:
    def __init__(self, conn: Connection[dict[str, Any]]):
        self.conn = conn

    def velocity(self, customer_pk: int, now: datetime, *, exclude_pk: int) -> Velocity:
        """Other transactions by this customer in the last minute, 5 minutes and hour."""
        row = self.conn.execute(
            """
            SELECT count(*) FILTER (WHERE created_at > %(since_1m)s) AS count_1m,
                   count(*) FILTER (WHERE created_at > %(since_5m)s) AS count_5m,
                   count(*) AS count_1h
            FROM transactions
            WHERE customer_id = %(customer_pk)s
              AND created_at > %(since_1h)s
              AND id <> %(exclude_pk)s
            """,
            {
                "customer_pk": customer_pk,
                "exclude_pk": exclude_pk,
                "since_1m": now - timedelta(minutes=1),
                "since_5m": now - timedelta(minutes=5),
                "since_1h": now - timedelta(hours=1),
            },
        ).fetchone()
        assert row is not None
        return Velocity(**row)

    def recent_transactions(self, customer_pk: int, since: datetime) -> list[tuple[str, datetime]]:
        rows = self.conn.execute(
            """
            SELECT transaction_id, created_at
            FROM transactions
            WHERE customer_id = %(customer_pk)s AND created_at > %(since)s
            """,
            {"customer_pk": customer_pk, "since": since},
        ).fetchall()
        return [(str(r["transaction_id"]), r["created_at"]) for r in rows]

    def baseline(
        self, customer_pk: int, currency: str, now: datetime, *, exclude_pk: int
    ) -> Baseline:
        """Spending over the last 30 days. Per currency: 500 INR and 500 USD don't compare."""
        row = self.conn.execute(
            """
            SELECT count(*) AS count, round(avg(amount), 2) AS avg, max(amount) AS max
            FROM transactions
            WHERE customer_id = %(customer_pk)s
              AND created_at > %(since)s
              AND currency = %(currency)s
              AND status NOT IN ('FLAGGED', 'CONFIRMED_FRAUD')
              AND id <> %(exclude_pk)s
            """,
            {
                "customer_pk": customer_pk,
                "since": now - BASELINE_WINDOW,
                "currency": currency,
                "exclude_pk": exclude_pk,
            },
        ).fetchone()
        assert row is not None
        return Baseline(**row)

    def known_places(self, customer_pk: int, now: datetime, *, exclude_pk: int) -> KnownPlaces:
        """Devices and countries this customer has used in the last 90 days."""
        row = self.conn.execute(
            """
            SELECT coalesce(array_agg(DISTINCT device_id)
                            FILTER (WHERE device_id IS NOT NULL), '{}') AS devices,
                   coalesce(array_agg(DISTINCT country::text)
                            FILTER (WHERE country IS NOT NULL), '{}') AS countries
            FROM transactions
            WHERE customer_id = %(customer_pk)s
              AND created_at > %(since)s
              AND status NOT IN ('FLAGGED', 'CONFIRMED_FRAUD')
              AND id <> %(exclude_pk)s
            """,
            {"customer_pk": customer_pk, "since": now - KNOWN_WINDOW, "exclude_pk": exclude_pk},
        ).fetchone()
        assert row is not None
        return KnownPlaces(**row)

    def save(self, transaction_pk: int, f: Features) -> None:
        self.conn.execute(
            """
            INSERT INTO transaction_features (
                transaction_id, txn_count_1m, txn_count_5m, txn_count_1h,
                history_count_30d, avg_amount_30d, max_amount_30d,
                is_new_device, is_new_country, source
            )
            VALUES (
                %(transaction_pk)s, %(txn_count_1m)s, %(txn_count_5m)s, %(txn_count_1h)s,
                %(history_count_30d)s, %(avg_amount_30d)s, %(max_amount_30d)s,
                %(is_new_device)s, %(is_new_country)s, %(source)s
            )
            """,
            {
                "transaction_pk": transaction_pk,
                "txn_count_1m": f.txn_count_1m,
                "txn_count_5m": f.txn_count_5m,
                "txn_count_1h": f.txn_count_1h,
                "history_count_30d": f.history_count_30d,
                "avg_amount_30d": f.avg_amount_30d,
                "max_amount_30d": f.max_amount_30d,
                "is_new_device": f.is_new_device,
                "is_new_country": f.is_new_country,
                "source": f.source.value,
            },
        )
