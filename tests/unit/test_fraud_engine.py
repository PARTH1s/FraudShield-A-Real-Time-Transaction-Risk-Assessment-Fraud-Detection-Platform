from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.fraud_engine.rule_engine import RuleEngine
from app.fraud_engine.rule_registry import build_rules
from app.fraud_engine.rules import (
    HighAmountRule,
    HighVelocityRule,
    NewCountryRule,
    NewDeviceRule,
)
from app.fraud_engine.scoring import decide, rule_score
from app.models.assessment import Decision, Features, FeatureSource, RuleResult
from app.services.risk_service import RiskService

NOW = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)


class StubModel:
    version = "test"

    def __init__(self, probability: float = 0.0):
        self.probability = probability

    def predict(self, *_) -> float:
        return self.probability


def features(**overrides) -> Features:
    values = {
        "txn_count_1m": 1,
        "txn_count_5m": 1,
        "txn_count_1h": 1,
        "history_count_30d": 10,
        "avg_amount_30d": Decimal("100.00"),
        "max_amount_30d": Decimal("200.00"),
        "is_new_device": False,
        "is_new_country": False,
        "source": FeatureSource.REDIS,
    }
    return Features(**{**values, **overrides})


# --- rules --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("amount", "overrides", "triggered"),
    [
        ("500.00", {}, False),  # exactly 5x is still allowed
        ("500.01", {}, True),
        ("9999", {"history_count_30d": 4}, False),  # not enough history
        ("9999", {"history_count_30d": 5}, True),
        ("9999", {"history_count_30d": 0, "avg_amount_30d": None}, False),  # new customer
    ],
)
def test_high_amount_rule(amount, overrides, triggered) -> None:
    rule = HighAmountRule(score=25, multiplier=5, min_history=5)
    result = rule.evaluate(features(**overrides), Decimal(amount))
    assert result.triggered is triggered
    assert result.score == (25 if triggered else 0)


@pytest.mark.parametrize(("count", "triggered"), [(1, False), (10, False), (11, True)])
def test_high_velocity_rule(count, triggered) -> None:
    result = HighVelocityRule(score=25, max_txns_5m=10).evaluate(
        features(txn_count_5m=count), Decimal("1")
    )
    assert result.triggered is triggered
    assert result.score == (25 if triggered else 0)


@pytest.mark.parametrize("is_new", [True, False])
def test_new_device_rule(is_new) -> None:
    result = NewDeviceRule(score=15).evaluate(features(is_new_device=is_new), Decimal("1"))
    assert (result.triggered, result.score) == (is_new, 15 if is_new else 0)


@pytest.mark.parametrize("is_new", [True, False])
def test_new_country_rule(is_new) -> None:
    result = NewCountryRule(score=20).evaluate(features(is_new_country=is_new), Decimal("1"))
    assert (result.triggered, result.score) == (is_new, 20 if is_new else 0)


def test_reason_is_present_only_when_triggered() -> None:
    engine = RuleEngine(build_rules(get_settings()))
    results = engine.evaluate(features(txn_count_5m=12), Decimal("1"))
    assert len(results) == 4  # every rule reports, triggered or not
    assert {r.rule: r.reason for r in results if r.reason} == {
        "HIGH_VELOCITY": "12 transactions in 5 minutes (limit 10)"
    }


# --- scoring ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("score", "decision"),
    [
        (0, Decision.APPROVE),
        (29, Decision.APPROVE),
        (30, Decision.REVIEW),
        (69, Decision.REVIEW),
        (70, Decision.FLAG),
        (100, Decision.FLAG),
    ],
)
def test_decision_thresholds(score, decision) -> None:
    assert decide(score, review_threshold=30, flag_threshold=70) is decision


def test_rule_score_is_capped_at_100() -> None:
    assert rule_score([RuleResult("A", True, 80), RuleResult("B", True, 80)]) == 100


def test_all_signals_together_are_flagged() -> None:
    result = RiskService(get_settings(), StubModel()).assess(
        features(txn_count_5m=12, is_new_device=True, is_new_country=True), Decimal("9999"), NOW
    )
    assert result.final_risk_score == 85
    assert result.decision is Decision.FLAG
    assert result.degraded is False


def test_postgres_fallback_is_marked_degraded() -> None:
    result = RiskService(get_settings(), StubModel()).assess(
        features(source=FeatureSource.POSTGRES), Decimal("1"), NOW
    )
    assert (result.degraded, result.degraded_reason) == (True, "REDIS_UNAVAILABLE")


def test_thresholds_must_be_in_order() -> None:
    with pytest.raises(ValidationError):
        Settings(risk_review_threshold=80, risk_flag_threshold=70)
