import enum
from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any


class Decision(enum.StrEnum):
    APPROVE = "APPROVE"
    REVIEW = "REVIEW"
    FLAG = "FLAG"


class RiskLevel(enum.StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class FeatureSource(enum.StrEnum):
    REDIS = "REDIS"
    POSTGRES = "POSTGRES"  # fallback, used while Redis is unavailable


@dataclass(slots=True, frozen=True)
class Features:
    """What we know about a transaction when it is scored.

    Velocity counts include the transaction being scored. Everything else describes the
    customer's history *before* it.
    """

    txn_count_1m: int
    txn_count_5m: int
    txn_count_1h: int
    history_count_30d: int  # earlier transactions in the same currency
    avg_amount_30d: Decimal | None
    max_amount_30d: Decimal | None
    is_new_device: bool
    is_new_country: bool
    source: FeatureSource


@dataclass(slots=True, frozen=True)
class RuleResult:
    """Every rule returns this same shape."""

    rule: str
    triggered: bool
    score: int
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True, frozen=True)
class Explanation:
    """How much one source (a rule or the ML model) added to the final score."""

    source: str  # "RULE" or "MODEL"
    name: str
    contribution: float
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True, frozen=True)
class Assessment:
    rule_score: int
    final_risk_score: float
    decision: Decision
    rule_results: list[RuleResult]
    degraded: bool
    degraded_reason: str | None = None
    ml_score: float | None = None  # model probability x 100; None if the model was down
    model_version: str | None = None
    explanation: list[Explanation] = field(default_factory=list)
    created_at: datetime | None = None  # set by the database

    @property
    def risk_level(self) -> RiskLevel:
        return {
            Decision.APPROVE: RiskLevel.LOW,
            Decision.REVIEW: RiskLevel.MEDIUM,
            Decision.FLAG: RiskLevel.HIGH,
        }[self.decision]

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "Assessment":
        results = [RuleResult(**r) for r in row["rule_results"]]
        if row["explanation"] is not None:
            explanation = [Explanation(**e) for e in row["explanation"]]
        else:  # stored before Phase 4: rules were the whole score
            explanation = [
                Explanation("RULE", r.rule, float(r.score), r.reason or "")
                for r in results
                if r.triggered
            ]
        ml = row["ml_score"]
        return cls(
            rule_score=int(row["rule_score"]),
            final_risk_score=float(row["final_risk_score"]),
            decision=Decision(row["decision"]),
            rule_results=results,
            degraded=row["degraded"],
            degraded_reason=row["degraded_reason"],
            ml_score=float(ml) if ml is not None else None,
            model_version=row["model_version"],
            explanation=explanation,
            created_at=row["created_at"],
        )
