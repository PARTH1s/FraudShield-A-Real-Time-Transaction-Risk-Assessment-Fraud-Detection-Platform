"""All SQL for the `users` table.

Rules for every repository:
- Hand-written SQL only, always with bound parameters (%(name)s). Never build SQL with
  f-strings or string concatenation; that is how SQL injection happens.
- No business rules here, and no commits: the caller owns the transaction.
"""

from typing import Any

from psycopg import Connection

from app.models.user import Role, User


class UserRepository:
    def __init__(self, conn: Connection[dict[str, Any]]):
        self.conn = conn

    def get_by_id(self, user_id: int) -> User | None:
        row = self.conn.execute(
            """
            SELECT id, email, full_name, hashed_password, role, is_active, created_at
            FROM users
            WHERE id = %(id)s
            """,
            {"id": user_id},
        ).fetchone()
        return User.from_row(row) if row else None

    def get_by_email(self, email: str) -> User | None:
        # Matches the unique index on lower(email), so this is an index lookup.
        row = self.conn.execute(
            """
            SELECT id, email, full_name, hashed_password, role, is_active, created_at
            FROM users
            WHERE lower(email) = lower(%(email)s)
            """,
            {"email": email},
        ).fetchone()
        return User.from_row(row) if row else None

    def create(self, *, email: str, full_name: str, hashed_password: str, role: Role) -> User:
        """Insert a user. Raises psycopg.errors.UniqueViolation if the email is taken."""
        row = self.conn.execute(
            """
            INSERT INTO users (email, full_name, hashed_password, role)
            VALUES (lower(%(email)s), %(full_name)s, %(hashed_password)s, %(role)s)
            RETURNING id, email, full_name, hashed_password, role, is_active, created_at
            """,
            {
                "email": email,
                "full_name": full_name,
                "hashed_password": hashed_password,
                "role": role.value,
            },
        ).fetchone()
        assert row is not None  # INSERT ... RETURNING always returns the new row
        return User.from_row(row)

    def update_role(self, user_id: int, role: Role) -> User | None:
        row = self.conn.execute(
            """
            UPDATE users
            SET role = %(role)s
            WHERE id = %(id)s
            RETURNING id, email, full_name, hashed_password, role, is_active, created_at
            """,
            {"id": user_id, "role": role.value},
        ).fetchone()
        return User.from_row(row) if row else None

    def list(self, *, offset: int, limit: int) -> list[User]:
        rows = self.conn.execute(
            """
            SELECT id, email, full_name, hashed_password, role, is_active, created_at
            FROM users
            ORDER BY id
            LIMIT %(limit)s OFFSET %(offset)s
            """,
            {"limit": limit, "offset": offset},
        ).fetchall()
        return [User.from_row(r) for r in rows]
