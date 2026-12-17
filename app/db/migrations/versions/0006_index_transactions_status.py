"""index transactions by status for the filtered list

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-17

`GET /transactions?status=...` walked the created_at index newest-first and threw away
every row with another status. Fine for common statuses, but rare ones (CLEARED,
CONFIRMED_FRAUD) meant reading most of the table: 52 ms on 1M rows, growing with it.
With this index Postgres reads only the matching rows, already in page order.
See docs/performance.md.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # CONCURRENTLY doesn't block inserts while the index builds, but can't run inside a
    # transaction block, hence the autocommit block.
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_transactions_status_created "
            "ON transactions (status, created_at DESC, id DESC)"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_transactions_status_created")
