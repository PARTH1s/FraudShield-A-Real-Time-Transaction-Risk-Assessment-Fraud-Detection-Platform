"""create customers, merchants and transactions

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-11

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The people paying. `external_id` is the id the payment client uses (e.g. "USER501").
    op.execute(
        """
        CREATE TABLE customers (
            id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            external_id VARCHAR(64) NOT NULL UNIQUE,
            created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )

    # The businesses being paid.
    op.execute(
        """
        CREATE TABLE merchants (
            id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            external_id VARCHAR(64)  NOT NULL UNIQUE,
            name        VARCHAR(255),
            category    VARCHAR(64),
            risk_level  VARCHAR(10)  NOT NULL DEFAULT 'UNKNOWN',
            created_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),

            CONSTRAINT ck_merchants_risk_level
                CHECK (risk_level IN ('UNKNOWN', 'LOW', 'MEDIUM', 'HIGH'))
        )
        """
    )

    op.execute(
        """
        CREATE TABLE transactions (
            id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

            -- Client-generated id of the payment, and the key for safe retries.
            transaction_id  UUID         NOT NULL,
            idempotency_key VARCHAR(255) NOT NULL,
            -- SHA-256 of the normalized request body, to detect a key reused for a different request.
            request_hash    CHAR(64)     NOT NULL,

            customer_id     BIGINT       NOT NULL REFERENCES customers (id),
            merchant_id     BIGINT       NOT NULL REFERENCES merchants (id),
            submitted_by    BIGINT       REFERENCES users (id),

            amount          NUMERIC(14, 2) NOT NULL,
            currency        CHAR(3)      NOT NULL,
            device_id       VARCHAR(100),
            ip_address      INET,
            country         CHAR(2),

            status          VARCHAR(20)  NOT NULL DEFAULT 'RECEIVED',
            created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),

            CONSTRAINT uq_transactions_transaction_id  UNIQUE (transaction_id),
            CONSTRAINT uq_transactions_idempotency_key UNIQUE (idempotency_key),
            CONSTRAINT ck_transactions_amount_positive CHECK (amount > 0),
            CONSTRAINT ck_transactions_currency        CHECK (currency ~ '^[A-Z]{3}$'),
            CONSTRAINT ck_transactions_country         CHECK (country ~ '^[A-Z]{2}$'),
            CONSTRAINT ck_transactions_status
                CHECK (status IN ('RECEIVED', 'APPROVED', 'UNDER_REVIEW', 'FLAGGED'))
        )
        """
    )

    # Each index matches a real query:
    #   customer history and velocity features  -> (customer_id, created_at DESC)
    #   merchant views                           -> (merchant_id, created_at DESC)
    #   "has this device been seen?" features    -> (device_id, created_at DESC), only non-null
    #   the newest-first list endpoint           -> (created_at DESC)
    op.execute(
        "CREATE INDEX ix_transactions_customer_created "
        "ON transactions (customer_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX ix_transactions_merchant_created "
        "ON transactions (merchant_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX ix_transactions_device_created "
        "ON transactions (device_id, created_at DESC) WHERE device_id IS NOT NULL"
    )
    op.execute("CREATE INDEX ix_transactions_created ON transactions (created_at DESC)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS transactions")
    op.execute("DROP TABLE IF EXISTS merchants")
    op.execute("DROP TABLE IF EXISTS customers")
