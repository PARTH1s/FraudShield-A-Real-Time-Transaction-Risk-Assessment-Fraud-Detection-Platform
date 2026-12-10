"""PostgreSQL access with psycopg 3 and a connection pool. No ORM: all SQL is hand-written
in `app/repositories/`."""

from collections.abc import Iterator
from typing import Any

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.core.config import get_settings

_pool: ConnectionPool | None = None


def get_pool() -> ConnectionPool:
    """Create the pool lazily on first use, so importing this module never opens connections."""
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            conninfo=get_settings().database_url,
            min_size=1,
            max_size=20,
            timeout=5,  # seconds to wait for a free connection before failing
            kwargs={"row_factory": dict_row},  # rows come back as dicts
            # Test each connection before handing it out, so a Postgres restart doesn't
            # leave dead connections in the pool.
            check=ConnectionPool.check_connection,
            open=True,
        )
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


def get_db() -> Iterator[Connection[dict[str, Any]]]:
    """FastAPI dependency: borrow one connection per request.

    The pool's context manager commits if the request succeeds and rolls back if an
    exception escapes, then returns the connection to the pool.
    """
    with get_pool().connection() as conn:
        yield conn
