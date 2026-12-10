"""Repository tests against real PostgreSQL: they check that the SQL and the database
constraints do what we expect."""

import psycopg
import pytest
from psycopg.errors import CheckViolation, UniqueViolation

from app.models.user import Role, User
from app.repositories.user_repository import UserRepository


def _create(repo: UserRepository, email: str = "a@example.com", role: Role = Role.ANALYST) -> User:
    return repo.create(email=email, full_name="A", hashed_password="x", role=role)


def test_create_returns_typed_user(db: psycopg.Connection) -> None:
    user = _create(UserRepository(db), email="Mixed.Case@Example.com")
    assert isinstance(user, User)
    assert user.id > 0
    assert user.email == "mixed.case@example.com"  # stored lowercased
    assert user.role is Role.ANALYST
    assert user.is_active is True
    assert user.created_at.tzinfo is not None  # TIMESTAMPTZ


def test_get_by_email_is_case_insensitive(db: psycopg.Connection) -> None:
    repo = UserRepository(db)
    created = _create(repo)
    found = repo.get_by_email("A@EXAMPLE.COM")
    assert found is not None and found.id == created.id


def test_missing_rows_return_none(db: psycopg.Connection) -> None:
    repo = UserRepository(db)
    assert repo.get_by_id(999_999) is None
    assert repo.get_by_email("nobody@example.com") is None
    assert repo.update_role(999_999, Role.ADMIN) is None


def test_unique_index_blocks_duplicate_email_in_any_case(db: psycopg.Connection) -> None:
    repo = UserRepository(db)
    _create(repo, email="dup@example.com")
    with pytest.raises(UniqueViolation), db.transaction():
        # Bypass the repository's lowercasing to prove the *index* enforces it.
        db.execute(
            "INSERT INTO users (email, full_name, hashed_password) VALUES (%s, 'B', 'x')",
            ("DUP@example.com",),
        )


def test_check_constraint_rejects_unknown_role(db: psycopg.Connection) -> None:
    with pytest.raises(CheckViolation), db.transaction():
        db.execute(
            "INSERT INTO users (email, full_name, hashed_password, role) "
            "VALUES ('r@example.com', 'R', 'x', 'SUPERUSER')"
        )


def test_id_cannot_be_set_manually(db: psycopg.Connection) -> None:
    # GENERATED ALWAYS AS IDENTITY: ids come only from the database.
    with pytest.raises(psycopg.errors.GeneratedAlways), db.transaction():
        db.execute(
            "INSERT INTO users (id, email, full_name, hashed_password) "
            "VALUES (42, 'id@example.com', 'I', 'x')"
        )


def test_update_role(db: psycopg.Connection) -> None:
    repo = UserRepository(db)
    user = _create(repo)
    updated = repo.update_role(user.id, Role.ADMIN)
    assert updated is not None and updated.role is Role.ADMIN


def test_list_is_paginated_and_ordered(db: psycopg.Connection) -> None:
    repo = UserRepository(db)
    ids = [_create(repo, email=f"u{i}@example.com").id for i in range(5)]
    assert [u.id for u in repo.list(offset=0, limit=2)] == ids[:2]
    assert [u.id for u in repo.list(offset=4, limit=2)] == ids[4:]
