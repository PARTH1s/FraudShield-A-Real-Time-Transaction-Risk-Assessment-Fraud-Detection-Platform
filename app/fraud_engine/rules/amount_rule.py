from decimal import Decimal

from app.fraud_engine.rules.base import Rule
from app.models.assessment import Features


class HighAmountRule(Rule):
    """The amount is far above what this customer normally spends."""

    name = "HIGH_AMOUNT"

    def __init__(self, score: int, multiplier: int, min_history: int):
        super().__init__(score)
        self.multiplier = multiplier
        self.min_history = min_history

    def check(self, features: Features, amount: Decimal) -> str | None:
        avg = features.avg_amount_30d
        # An average of one or two payments says nothing about "normal", so wait for history.
        if not avg or features.history_count_30d < self.min_history:
            return None
        if amount <= avg * self.multiplier:
            return None
        return f"Amount {amount:.2f} is {amount / avg:.1f}x the 30-day average of {avg:.2f}"
