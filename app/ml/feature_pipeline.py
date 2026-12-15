"""The one place that turns features into the model's input vector.

Training and the live API both call `to_vector`. If they each had their own copy, the two
would slowly drift apart ("training/serving skew") and the model would quietly get worse.
"""

import math
from datetime import datetime
from decimal import Decimal

from app.models.assessment import Features

FEATURE_NAMES: tuple[str, ...] = (
    "log_amount",
    "amount_to_avg_30d",
    "amount_to_max_30d",
    "has_history",
    "log_history_count_30d",
    "txn_count_1m",
    "txn_count_5m",
    "txn_count_1h",
    "is_new_device",
    "is_new_country",
    "hour_of_day_utc",
)


def to_vector(features: Features, amount: Decimal | float, at: datetime) -> list[float]:
    amt = float(amount)
    avg = float(features.avg_amount_30d) if features.avg_amount_30d else 0.0
    mx = float(features.max_amount_30d) if features.max_amount_30d else 0.0
    return [
        math.log1p(amt),
        amt / avg if avg > 0 else 0.0,  # 0 = unknown; `has_history` tells the model which
        amt / mx if mx > 0 else 0.0,
        1.0 if features.history_count_30d > 0 else 0.0,
        math.log1p(features.history_count_30d),
        float(features.txn_count_1m),
        float(features.txn_count_5m),
        float(features.txn_count_1h),
        float(features.is_new_device),
        float(features.is_new_country),
        float(at.hour),
    ]
