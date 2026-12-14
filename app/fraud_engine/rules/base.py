from abc import ABC, abstractmethod
from decimal import Decimal

from app.models.assessment import Features, RuleResult


class Rule(ABC):
    """One independent fraud check. Subclasses only decide *why* they triggered."""

    name: str

    def __init__(self, score: int):
        self.score = score

    def evaluate(self, features: Features, amount: Decimal) -> RuleResult:
        reason = self.check(features, amount)
        triggered = reason is not None
        return RuleResult(
            rule=self.name,
            triggered=triggered,
            score=self.score if triggered else 0,
            reason=reason,
        )

    @abstractmethod
    def check(self, features: Features, amount: Decimal) -> str | None:
        """Return a human-readable reason if the rule triggers, otherwise None."""
