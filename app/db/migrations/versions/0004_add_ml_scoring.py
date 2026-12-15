"""add ML score to assessments and a model_versions table

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-15

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE model_versions (
            id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            version         VARCHAR(50)  NOT NULL UNIQUE,
            algorithm       VARCHAR(100) NOT NULL,
            artifact_sha256 CHAR(64)     NOT NULL,
            feature_names   JSONB        NOT NULL,
            metrics         JSONB        NOT NULL,
            trained_at      TIMESTAMPTZ  NOT NULL,
            is_active       BOOLEAN      NOT NULL DEFAULT FALSE,
            registered_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW()
        )
        """
    )
    # At most one active model, enforced by the database.
    op.execute(
        "CREATE UNIQUE INDEX ux_model_versions_one_active ON model_versions (is_active) "
        "WHERE is_active"
    )

    # Nullable: assessments made before the model existed (or while it was down) have no ML score.
    op.execute(
        """
        ALTER TABLE fraud_assessments
            ADD COLUMN ml_score      NUMERIC(5, 2),
            ADD COLUMN model_version VARCHAR(50),
            ADD COLUMN explanation   JSONB,
            ADD CONSTRAINT ck_fraud_assessments_ml_score CHECK (ml_score BETWEEN 0 AND 100),
            ADD CONSTRAINT ck_fraud_assessments_model_version
                CHECK ((ml_score IS NULL) = (model_version IS NULL))
        """
    )
    op.execute(
        "CREATE INDEX ix_fraud_assessments_model_version ON fraud_assessments (model_version)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_fraud_assessments_model_version")
    op.execute(
        """
        ALTER TABLE fraud_assessments
            DROP COLUMN IF EXISTS explanation,
            DROP COLUMN IF EXISTS model_version,
            DROP COLUMN IF EXISTS ml_score
        """
    )
    op.execute("DROP TABLE IF EXISTS model_versions")
