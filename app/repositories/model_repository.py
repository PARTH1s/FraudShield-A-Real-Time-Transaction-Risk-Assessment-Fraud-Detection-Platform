"""SQL for `model_versions`: which models exist and which one is serving."""

from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb


class ModelVersionRepository:
    def __init__(self, conn: Connection[dict[str, Any]]):
        self.conn = conn

    def register_active(self, metadata: dict[str, Any]) -> None:
        """Record the loaded model and make it the only active one (idempotent)."""
        self.conn.execute(
            """
            INSERT INTO model_versions (
                version, algorithm, artifact_sha256, feature_names, metrics, trained_at
            )
            VALUES (
                %(version)s, %(algorithm)s, %(sha)s, %(features)s, %(metrics)s, %(trained_at)s
            )
            ON CONFLICT (version) DO NOTHING
            """,
            {
                "version": metadata["version"],
                "algorithm": metadata["algorithm"],
                "sha": metadata["artifact_sha256"],
                "features": Jsonb(metadata["feature_names"]),
                "metrics": Jsonb(
                    {
                        "test": metadata["metrics"]["test"],
                        "decisions": metadata["metrics"]["decisions"],
                        "dataset": metadata["dataset"],
                        "permutation_importance": metadata["permutation_importance"],
                    }
                ),
                "trained_at": metadata["trained_at"],
            },
        )
        # Two statements so the "one active" unique index is never violated in between.
        self.conn.execute(
            "UPDATE model_versions SET is_active = FALSE WHERE is_active AND version <> %(v)s",
            {"v": metadata["version"]},
        )
        self.conn.execute(
            "UPDATE model_versions SET is_active = TRUE WHERE version = %(v)s AND NOT is_active",
            {"v": metadata["version"]},
        )

    def get_active(self) -> dict[str, Any] | None:
        return self.conn.execute(
            """
            SELECT version, algorithm, artifact_sha256, metrics, trained_at, registered_at
            FROM model_versions
            WHERE is_active
            """
        ).fetchone()

    def live_decisions(self, version: str) -> list[dict[str, Any]]:
        """How the model's decisions have been split in production so far."""
        return self.conn.execute(
            """
            SELECT decision, count(*) AS count, round(avg(ml_score), 2)::float AS avg_ml_score
            FROM fraud_assessments
            WHERE model_version = %(v)s
            GROUP BY decision
            ORDER BY decision
            """,
            {"v": version},
        ).fetchall()
