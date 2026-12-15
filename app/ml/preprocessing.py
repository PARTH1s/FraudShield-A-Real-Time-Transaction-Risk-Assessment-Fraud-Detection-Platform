"""Point-in-time features for training, computed with pandas over a whole dataset.

Each row only sees transactions that happened *before* it (velocity also counts the row
itself, like the live API). Using later rows would leak the future into training.

The definitions mirror app/services/feature_service.py. `tests/ml/test_feature_parity.py`
runs real transactions through the API code and checks this module gets the same numbers.

One known difference: the API leaves FLAGGED transactions out of a customer's "normal"
behaviour, but training data has no decisions yet, so every earlier transaction counts here.
"""

from decimal import Decimal

import pandas as pd

from app.models.assessment import Features, FeatureSource


def point_in_time_features(df: pd.DataFrame) -> pd.DataFrame:
    """`df` needs customer_id, amount, currency, device_id, country and created_at (UTC)."""
    df = df.copy()
    df["created_at"] = pd.to_datetime(df["created_at"], utc=True)
    df["amount"] = df["amount"].astype(float)
    df["_row"] = range(len(df))
    df = df.sort_values(["customer_id", "created_at", "_row"], kind="stable")

    by_customer = df.set_index("created_at").groupby("customer_id", sort=True)["amount"]
    for name, window in (
        ("txn_count_1m", "1min"),
        ("txn_count_5m", "5min"),
        ("txn_count_1h", "1h"),
    ):
        # window (t - w, t], so it includes the row itself
        df[name] = by_customer.rolling(window).count().to_numpy().astype(int)

    # 30-day baseline per customer and currency, excluding the row itself (closed="left")
    df = df.sort_values(["customer_id", "currency", "created_at", "_row"], kind="stable")
    baseline = df.set_index("created_at").groupby(["customer_id", "currency"], sort=True)["amount"]
    history = baseline.rolling("30D", closed="left").count().to_numpy()
    df["history_count_30d"] = pd.Series(history).fillna(0).astype(int).to_numpy()
    df["avg_amount_30d"] = baseline.rolling("30D", closed="left").mean().to_numpy().round(2)
    df["max_amount_30d"] = baseline.rolling("30D", closed="left").max().to_numpy()

    df = df.sort_values(["customer_id", "created_at", "_row"], kind="stable")
    for col, out in (("device_id", "is_new_device"), ("country", "is_new_country")):
        present = df[col].notna() & (df[col] != "")
        seen_before = df[present].groupby(["customer_id", col]).cumcount() > 0
        earlier_any = present.groupby(df["customer_id"]).cumsum() - present.astype(int) > 0
        df[out] = present & earlier_any & ~seen_before.reindex(df.index, fill_value=False)

    return df.sort_values("_row").drop(columns="_row")


def to_features(row: pd.Series) -> Features:
    def money(v: float) -> Decimal | None:  # same type the API gets from PostgreSQL
        return None if pd.isna(v) else Decimal(f"{v:.2f}")

    return Features(
        txn_count_1m=int(row.txn_count_1m),
        txn_count_5m=int(row.txn_count_5m),
        txn_count_1h=int(row.txn_count_1h),
        history_count_30d=int(row.history_count_30d),
        avg_amount_30d=money(row.avg_amount_30d),
        max_amount_30d=money(row.max_amount_30d),
        is_new_device=bool(row.is_new_device),
        is_new_country=bool(row.is_new_country),
        source=FeatureSource.POSTGRES,
    )
