from decimal import Decimal

from app.fraud_engine.rules.base import Rule
from app.models.assessment import Features


class NewCountryRule(Rule):
    """The customer has paid from other countries before, but never this one."""

    name = "NEW_COUNTRY"

    def check(self, features: Features, amount: Decimal) -> str | None:
        return "Country not previously used by this customer" if features.is_new_country else None
