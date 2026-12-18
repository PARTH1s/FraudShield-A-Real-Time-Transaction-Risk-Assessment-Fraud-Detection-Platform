"""The demo data script: repeatable, and never in production."""

from types import SimpleNamespace

import psycopg
import pytest

from scripts import seed_database


@pytest.fixture(autouse=True)
def _keep_pool_open(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(seed_database, "close_pool", lambda: None)


def _counts(db: psycopg.Connection) -> tuple[int, int, int]:
    row = db.execute(
        "SELECT (SELECT count(*) FROM users) AS u, (SELECT count(*) FROM customers) AS c, "
        "(SELECT count(*) FROM transactions) AS t"
    ).fetchone()
    return row["u"], row["c"], row["t"]


def test_seeding_twice_adds_nothing_new(db: psycopg.Connection) -> None:
    assert seed_database.main() == 0
    first = _counts(db)
    assert first == (3, 12, 12 * seed_database.PAYMENTS_PER_CUSTOMER)

    assert seed_database.main() == 0
    assert _counts(db) == first


def test_refuses_to_run_in_production(
    db: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = SimpleNamespace(app_env="production")
    monkeypatch.setattr(seed_database, "get_settings", lambda: settings)
    assert seed_database.main() == 1
    assert _counts(db) == (0, 0, 0)
