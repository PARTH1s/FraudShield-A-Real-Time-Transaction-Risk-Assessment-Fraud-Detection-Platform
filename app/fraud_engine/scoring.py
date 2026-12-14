from collections.abc import Iterable

from app.models.assessment import Decision, RuleResult

MAX_SCORE = 100


def rule_score(results: Iterable[RuleResult]) -> int:
    """Sum of the rule scores, capped at 100."""
    return min(MAX_SCORE, sum(r.score for r in results))


def decide(score: float, *, review_threshold: int, flag_threshold: int) -> Decision:
    """Thresholds are inclusive: with 30/70, 30 is REVIEW and 70 is FLAG."""
    if score >= flag_threshold:
        return Decision.FLAG
    if score >= review_threshold:
        return Decision.REVIEW
    return Decision.APPROVE
