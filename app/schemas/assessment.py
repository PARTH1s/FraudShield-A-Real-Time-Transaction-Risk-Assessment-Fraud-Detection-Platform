from datetime import datetime

from pydantic import BaseModel, Field

from app.models.assessment import Assessment, Decision, RiskLevel


class ExplanationResponse(BaseModel):
    source: str = Field(description="RULE or MODEL")
    name: str
    contribution: float = Field(description="Points this source added to the risk score")
    reason: str


class RiskResponse(BaseModel):
    risk_score: float = Field(description="0 (safe) to 100 (very risky)")
    rule_score: float
    ml_score: float | None = Field(description="Model fraud probability x 100")
    model_version: str | None
    risk_level: RiskLevel
    decision: Decision
    reasons: list[str] = Field(description="Codes of the rules that triggered")
    explanations: list[ExplanationResponse] = Field(
        description="What made up the score. Contributions add up to risk_score."
    )
    degraded: bool = Field(description="True if a dependency was down and a fallback was used")
    degraded_reason: str | None
    assessed_at: datetime | None

    @classmethod
    def from_assessment(cls, a: Assessment) -> "RiskResponse":
        triggered = [r.rule for r in a.rule_results if r.triggered]
        model_part = next((e for e in a.explanation if e.source == "MODEL"), None)
        if model_part and a.ml_score is not None and a.ml_score >= 50:
            triggered.append("HIGH_ML_SCORE")
        return cls(
            risk_score=a.final_risk_score,
            rule_score=a.rule_score,
            ml_score=a.ml_score,
            model_version=a.model_version,
            risk_level=a.risk_level,
            decision=a.decision,
            reasons=triggered,
            explanations=[
                ExplanationResponse(
                    source=e.source, name=e.name, contribution=e.contribution, reason=e.reason
                )
                for e in a.explanation
            ],
            degraded=a.degraded,
            degraded_reason=a.degraded_reason,
            assessed_at=a.created_at,
        )
