from collections.abc import Sequence
from decimal import Decimal

from app.fraud_engine.rules import Rule
from app.models.assessment import Features, RuleResult


class RuleEngine:
    """Runs every rule and returns every result, triggered or not."""

    def __init__(self, rules: Sequence[Rule]):
        self.rules = rules

    def evaluate(self, features: Features, amount: Decimal) -> list[RuleResult]:
        return [rule.evaluate(features, amount) for rule in self.rules]
