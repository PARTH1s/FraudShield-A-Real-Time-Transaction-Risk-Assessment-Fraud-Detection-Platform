"""add outbox events, fraud alerts, audit logs and review outcomes

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-16

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Analysts' verdicts become transaction statuses.
    op.execute("ALTER TABLE transactions DROP CONSTRAINT ck_transactions_status")
    op.execute(
        """
        ALTER TABLE transactions ADD CONSTRAINT ck_transactions_status
            CHECK (status IN ('RECEIVED', 'APPROVED', 'UNDER_REVIEW', 'FLAGGED',
                              'CONFIRMED_FRAUD', 'CLEARED'))
        """
    )

    # Transactional outbox: written in the same database transaction as the decision, so an
    # event exists if and only if the decision was committed. Workers process it later.
    op.execute(
        """
        CREATE TABLE outbox_events (
            id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            event_type   VARCHAR(50) NOT NULL,
            aggregate_id BIGINT      NOT NULL,
            payload      JSONB       NOT NULL,
            created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            processed_at TIMESTAMPTZ,
            attempts     INTEGER     NOT NULL DEFAULT 0,
            last_error   TEXT,
            CONSTRAINT uq_outbox_events_type_aggregate UNIQUE (event_type, aggregate_id)
        )
        """
    )
    # Small partial index: the relay only ever looks for unprocessed events.
    op.execute(
        "CREATE INDEX ix_outbox_events_pending ON outbox_events (created_at) "
        "WHERE processed_at IS NULL"
    )

    op.execute(
        """
        CREATE TABLE fraud_alerts (
            id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            transaction_id   BIGINT      NOT NULL REFERENCES transactions (id) ON DELETE CASCADE,
            severity         VARCHAR(10) NOT NULL,
            status           VARCHAR(20) NOT NULL DEFAULT 'OPEN',
            assigned_to      BIGINT      REFERENCES users (id),
            resolution       VARCHAR(20),
            resolution_notes TEXT,
            resolved_by      BIGINT      REFERENCES users (id),
            resolved_at      TIMESTAMPTZ,
            notified_at      TIMESTAMPTZ,
            notify_attempts  INTEGER     NOT NULL DEFAULT 0,
            created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_fraud_alerts_transaction UNIQUE (transaction_id),
            CONSTRAINT ck_fraud_alerts_severity CHECK (severity IN ('MEDIUM', 'HIGH')),
            CONSTRAINT ck_fraud_alerts_status CHECK (status IN ('OPEN', 'IN_REVIEW', 'RESOLVED')),
            CONSTRAINT ck_fraud_alerts_resolution
                CHECK (resolution IN ('CONFIRMED_FRAUD', 'FALSE_POSITIVE')),
            -- The workflow rules, enforced by the database as well as the code:
            CONSTRAINT ck_fraud_alerts_in_review_assigned
                CHECK (status = 'OPEN' OR assigned_to IS NOT NULL),
            CONSTRAINT ck_fraud_alerts_resolved_complete
                CHECK ((status = 'RESOLVED') = (resolution IS NOT NULL
                                                AND resolved_by IS NOT NULL
                                                AND resolved_at IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_fraud_alerts_queue ON fraud_alerts (status, severity, created_at DESC)"
    )
    op.execute("CREATE INDEX ix_fraud_alerts_assignee ON fraud_alerts (assigned_to, status)")
    op.execute(
        "CREATE INDEX ix_fraud_alerts_unnotified ON fraud_alerts (created_at) "
        "WHERE notified_at IS NULL"
    )

    # No foreign key on actor_id: the audit trail must outlive the rows it talks about.
    op.execute(
        """
        CREATE TABLE audit_logs (
            id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            actor_id    BIGINT,
            actor_email VARCHAR(255),
            action      VARCHAR(50)  NOT NULL,
            entity_type VARCHAR(50)  NOT NULL,
            entity_id   VARCHAR(100) NOT NULL,
            changes     JSONB        NOT NULL DEFAULT '{}'::jsonb,
            created_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_audit_logs_entity ON audit_logs (entity_type, entity_id, created_at DESC)"
    )
    op.execute("CREATE INDEX ix_audit_logs_actor ON audit_logs (actor_id, created_at DESC)")
    op.execute("CREATE INDEX ix_audit_logs_created ON audit_logs (created_at DESC)")

    # Append-only: the database itself refuses to change or delete audit rows.
    op.execute(
        """
        CREATE FUNCTION audit_logs_block_changes() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit_logs is append-only (% is not allowed)', TG_OP
                USING ERRCODE = 'insufficient_privilege';
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER audit_logs_append_only
            BEFORE UPDATE OR DELETE ON audit_logs
            FOR EACH ROW EXECUTE FUNCTION audit_logs_block_changes()
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS audit_logs")
    op.execute("DROP FUNCTION IF EXISTS audit_logs_block_changes()")
    op.execute("DROP TABLE IF EXISTS fraud_alerts")
    op.execute("DROP TABLE IF EXISTS outbox_events")
    op.execute(
        "UPDATE transactions SET status = CASE WHEN status = 'CONFIRMED_FRAUD' THEN 'FLAGGED' "
        "ELSE 'APPROVED' END WHERE status IN ('CONFIRMED_FRAUD', 'CLEARED')"
    )
    op.execute("ALTER TABLE transactions DROP CONSTRAINT ck_transactions_status")
    op.execute(
        """
        ALTER TABLE transactions ADD CONSTRAINT ck_transactions_status
            CHECK (status IN ('RECEIVED', 'APPROVED', 'UNDER_REVIEW', 'FLAGGED'))
        """
    )
