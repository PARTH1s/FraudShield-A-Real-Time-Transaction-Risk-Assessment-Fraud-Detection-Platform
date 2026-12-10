"""create users table

Revision ID: 0001
Revises:
Create Date: 2026-12-10

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE users (
            id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            email           VARCHAR(255) NOT NULL,
            full_name       VARCHAR(120) NOT NULL,
            hashed_password VARCHAR(255) NOT NULL,
            role            VARCHAR(20)  NOT NULL DEFAULT 'ANALYST',
            is_active       BOOLEAN      NOT NULL DEFAULT TRUE,
            created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),

            CONSTRAINT ck_users_role CHECK (role IN ('ADMIN', 'ANALYST'))
        )
        """
    )
    # Case-insensitive uniqueness: "A@x.com" and "a@x.com" are the same account.
    # Also serves lookups that use WHERE lower(email) = lower(...).
    op.execute("CREATE UNIQUE INDEX ux_users_email_lower ON users (lower(email))")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS users")
