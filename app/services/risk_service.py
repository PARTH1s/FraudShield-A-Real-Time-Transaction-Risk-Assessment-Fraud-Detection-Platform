from decimal import Decimal

from app.core.config import Settings
from app.fraud_engine.rule_engine import RuleEngine
from app.fraud_engine.rule_registry import build_rules
from app.fraud_engine.scoring import decide, rule_score
from app.models.assessment import Assessment, Features, FeatureSource


class RiskService:
    """Turns features into a decision. No I/O, so it is easy to test."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.engine = RuleEngine(build_rules(settings))

    def assess(self, features: Features, amount: Decimal) -> Assessment:
        results = self.engine.evaluate(features, amount)
        score = rule_score(results)
        # A fallback is never silent: the assessment records that it was degraded and why.
        degraded = features.source is not FeatureSource.REDIS
        return Assessment(
            rule_score=score,
            final_risk_score=float(score),  # Phase 4 combines this with the ML score
            decision=decide(
                score,
                review_threshold=self.settings.risk_review_threshold,
                flag_threshold=self.settings.risk_flag_threshold,
            ),
            rule_results=results,
            degraded=degraded,
            degraded_reason="REDIS_UNAVAILABLE" if degraded else None,
        )
