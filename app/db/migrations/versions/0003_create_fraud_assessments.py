"""create transaction_features and fraud_assessments

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-14

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The exact inputs each score was based on. Kept apart from `transactions` so the core
    # record stays small, and so these can be reused later as ML training data.
    op.execute(
        """
        CREATE TABLE transaction_features (
            transaction_id    BIGINT PRIMARY KEY REFERENCES transactions (id),

            -- Velocity counts include the transaction itself.
            txn_count_1m      INTEGER NOT NULL,
            txn_count_5m      INTEGER NOT NULL,
            txn_count_1h      INTEGER NOT NULL,

            -- The customer's history before this transaction, in the same currency.
            history_count_30d INTEGER NOT NULL,
            avg_amount_30d    NUMERIC(14, 2),
            max_amount_30d    NUMERIC(14, 2),

            is_new_device     BOOLEAN NOT NULL,
            is_new_country    BOOLEAN NOT NULL,

            source            VARCHAR(10) NOT NULL,
            created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),

            CONSTRAINT ck_transaction_features_source CHECK (source IN ('REDIS', 'POSTGRES'))
        )
        """
    )

    op.execute(
        """
        CREATE TABLE fraud_assessments (
            id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            transaction_id   BIGINT        NOT NULL REFERENCES transactions (id),

            rule_score       NUMERIC(5, 2) NOT NULL,
            final_risk_score NUMERIC(5, 2) NOT NULL,
            decision         VARCHAR(10)   NOT NULL,
            rule_results     JSONB         NOT NULL,

            -- TRUE when a dependency was down and a fallback was used.
            degraded         BOOLEAN       NOT NULL DEFAULT FALSE,
            degraded_reason  VARCHAR(100),
            created_at       TIMESTAMPTZ   NOT NULL DEFAULT NOW(),

            CONSTRAINT uq_fraud_assessments_transaction UNIQUE (transaction_id),
            CONSTRAINT ck_fraud_assessments_rule_score  CHECK (rule_score BETWEEN 0 AND 100),
            CONSTRAINT ck_fraud_assessments_final_score CHECK (final_risk_score BETWEEN 0 AND 100),
            CONSTRAINT ck_fraud_assessments_decision
                CHECK (decision IN ('APPROVE', 'REVIEW', 'FLAG')),
            CONSTRAINT ck_fraud_assessments_degraded_reason
                CHECK (degraded = (degraded_reason IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_fraud_assessments_decision_created "
        "ON fraud_assessments (decision, created_at DESC)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS fraud_assessments")
    op.execute("DROP TABLE IF EXISTS transaction_features")
