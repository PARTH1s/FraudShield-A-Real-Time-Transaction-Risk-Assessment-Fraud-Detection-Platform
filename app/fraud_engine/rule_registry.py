from app.core.config import Settings
from app.fraud_engine.rules import (
    HighAmountRule,
    HighVelocityRule,
    NewCountryRule,
    NewDeviceRule,
    Rule,
)


def build_rules(settings: Settings) -> list[Rule]:
    """The active rules. To add one: write a Rule subclass and list it here."""
    return [
        HighAmountRule(
            score=settings.rule_high_amount_score,
            multiplier=settings.rule_high_amount_multiplier,
            min_history=settings.rule_high_amount_min_history,
        ),
        HighVelocityRule(
            score=settings.rule_high_velocity_score,
            max_txns_5m=settings.rule_high_velocity_max_5m,
        ),
        NewDeviceRule(score=settings.rule_new_device_score),
        NewCountryRule(score=settings.rule_new_country_score),
    ]
