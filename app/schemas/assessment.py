from datetime import datetime

from pydantic import BaseModel, Field

from app.models.assessment import Assessment, Decision, RiskLevel


class Explanation(BaseModel):
    rule: str
    contribution: float = Field(description="Points this rule added to the risk score")
    reason: str


class RiskResponse(BaseModel):
    risk_score: float = Field(description="0 (safe) to 100 (very risky)")
    risk_level: RiskLevel
    decision: Decision
    reasons: list[str] = Field(description="Codes of the rules that triggered")
    explanations: list[Explanation]
    degraded: bool = Field(description="True if a dependency was down and a fallback was used")
    degraded_reason: str | None
    assessed_at: datetime | None

    @classmethod
    def from_assessment(cls, a: Assessment) -> "RiskResponse":
        triggered = [r for r in a.rule_results if r.triggered]
        return cls(
            risk_score=a.final_risk_score,
            risk_level=a.risk_level,
            decision=a.decision,
            reasons=[r.rule for r in triggered],
            explanations=[
                Explanation(rule=r.rule, contribution=r.score, reason=r.reason or "")
                for r in triggered
            ],
            degraded=a.degraded,
            degraded_reason=a.degraded_reason,
            assessed_at=a.created_at,
        )
