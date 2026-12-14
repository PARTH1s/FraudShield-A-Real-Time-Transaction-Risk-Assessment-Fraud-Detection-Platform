from decimal import Decimal

from app.fraud_engine.rules.base import Rule
from app.models.assessment import Features


class NewDeviceRule(Rule):
    """The customer has used other devices before, but never this one."""

    name = "NEW_DEVICE"

    def check(self, features: Features, amount: Decimal) -> str | None:
        return "Device not previously used by this customer" if features.is_new_device else None
