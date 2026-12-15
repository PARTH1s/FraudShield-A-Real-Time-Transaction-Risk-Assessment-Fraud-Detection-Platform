import logging
from datetime import datetime
from decimal import Decimal

from app.core.config import Settings
from app.fraud_engine.rule_engine import RuleEngine
from app.fraud_engine.rule_registry import build_rules
from app.fraud_engine.scoring import decide, rule_score
from app.ml.predict import FraudModel
from app.models.assessment import Assessment, Explanation, Features, FeatureSource

logger = logging.getLogger(__name__)


class RiskService:
    """Turns features into a decision by combining the rule engine and the ML model.

        final = rule_weight * rule_score + ml_weight * (ML probability * 100)

    If the model is unavailable, the final score falls back to the plain rule score and the
    assessment is marked degraded. The fallback must not lower scores: an outage must never
    quietly approve more payments.
    """

    def __init__(self, settings: Settings, model: FraudModel | None):
        self.settings = settings
        self.model = model
        self.engine = RuleEngine(build_rules(settings))

    def assess(self, features: Features, amount: Decimal, at: datetime) -> Assessment:
        results = self.engine.evaluate(features, amount)
        rules = rule_score(results)
        degraded: list[str] = []
        if features.source is not FeatureSource.REDIS:
            degraded.append("REDIS_UNAVAILABLE")

        probability = self._predict(features, amount, at)
        triggered = [r for r in results if r.triggered]
        if probability is None:
            degraded.append("MODEL_UNAVAILABLE")
            final = float(rules)
            explanation = [
                Explanation("RULE", r.rule, float(r.score), r.reason or "") for r in triggered
            ]
            ml_score = model_version = None
        else:
            rw, mw = self.settings.risk_rule_weight, self.settings.risk_ml_weight
            ml_score = round(probability * 100, 2)
            model_version = self.model.version if self.model else None
            final = round(rw * rules + mw * ml_score, 2)
            explanation = [
                Explanation("RULE", r.rule, round(rw * r.score, 2), r.reason or "")
                for r in triggered
            ]
            if mw > 0:
                explanation.append(
                    Explanation(
                        "MODEL",
                        "ML_MODEL",
                        round(mw * ml_score, 2),
                        f"Model v{model_version} estimates a {probability:.1%} chance of fraud",
                    )
                )

        return Assessment(
            rule_score=rules,
            final_risk_score=final,
            decision=decide(
                final,
                review_threshold=self.settings.risk_review_threshold,
                flag_threshold=self.settings.risk_flag_threshold,
            ),
            rule_results=results,
            degraded=bool(degraded),
            degraded_reason=",".join(degraded) or None,
            ml_score=ml_score,
            model_version=model_version,
            explanation=explanation,
        )

    def _predict(self, features: Features, amount: Decimal, at: datetime) -> float | None:
        if self.model is None:
            return None
        try:
            return self.model.predict(features, amount, at)
        except Exception:
            logger.exception("Model prediction failed; scoring with rules only")
            return None
