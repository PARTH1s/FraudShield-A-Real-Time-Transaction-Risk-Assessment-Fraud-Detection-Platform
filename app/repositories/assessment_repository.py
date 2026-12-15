"""SQL for the `fraud_assessments` table."""

from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb

from app.models.assessment import Assessment


class AssessmentRepository:
    def __init__(self, conn: Connection[dict[str, Any]]):
        self.conn = conn

    def create(self, transaction_pk: int, a: Assessment) -> Assessment:
        row = self.conn.execute(
            """
            INSERT INTO fraud_assessments (
                transaction_id, rule_score, final_risk_score, decision,
                rule_results, degraded, degraded_reason,
                ml_score, model_version, explanation
            )
            VALUES (
                %(transaction_pk)s, %(rule_score)s, %(final_risk_score)s, %(decision)s,
                %(rule_results)s, %(degraded)s, %(degraded_reason)s,
                %(ml_score)s, %(model_version)s, %(explanation)s
            )
            RETURNING rule_score, final_risk_score, decision, rule_results, degraded,
                      degraded_reason, ml_score, model_version, explanation, created_at
            """,
            {
                "transaction_pk": transaction_pk,
                "rule_score": a.rule_score,
                "final_risk_score": a.final_risk_score,
                "decision": a.decision.value,
                "rule_results": Jsonb([r.to_dict() for r in a.rule_results]),
                "degraded": a.degraded,
                "degraded_reason": a.degraded_reason,
                "ml_score": a.ml_score,
                "model_version": a.model_version,
                "explanation": Jsonb([e.to_dict() for e in a.explanation]),
            },
        ).fetchone()
        assert row is not None
        return Assessment.from_row(row)

    def get_by_transaction(self, transaction_pk: int) -> Assessment | None:
        row = self.conn.execute(
            """
            SELECT rule_score, final_risk_score, decision, rule_results, degraded,
                   degraded_reason, ml_score, model_version, explanation, created_at
            FROM fraud_assessments
            WHERE transaction_id = %(transaction_pk)s
            """,
            {"transaction_pk": transaction_pk},
        ).fetchone()
        return Assessment.from_row(row) if row else None
