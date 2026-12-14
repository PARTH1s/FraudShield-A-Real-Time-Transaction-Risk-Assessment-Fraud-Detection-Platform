from decimal import Decimal

from app.fraud_engine.rules.base import Rule
from app.models.assessment import Features


class HighVelocityRule(Rule):
    """Too many transactions in a short time."""

    name = "HIGH_VELOCITY"

    def __init__(self, score: int, max_txns_5m: int):
        super().__init__(score)
        self.max_txns_5m = max_txns_5m

    def check(self, features: Features, amount: Decimal) -> str | None:
        if features.txn_count_5m <= self.max_txns_5m:
            return None
        return f"{features.txn_count_5m} transactions in 5 minutes (limit {self.max_txns_5m})"
