"""PostgreSQL access with psycopg 3 and a connection pool. No ORM: all SQL is hand-written
in `app/repositories/`."""

import threading
from collections.abc import Iterator
from typing import Any

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.core.config import get_settings

_pool: ConnectionPool | None = None
_pool_lock = threading.Lock()


def get_pool() -> ConnectionPool:
    """Create the pool lazily on first use, so importing this module never opens connections.

    Thread-safe: without the lock, many threads asking for the pool at the same moment
    would each create their own pool and exhaust Postgres' connection limit.
    """
    global _pool
    if _pool is not None:
        return _pool
    with _pool_lock:
        if _pool is None:  # re-check: another thread may have created it while we waited
            _pool = _new_pool()
    return _pool


def _new_pool() -> ConnectionPool:
    settings = get_settings()
    return ConnectionPool(
        conninfo=settings.database_url,
        min_size=settings.db_pool_min_size,
        max_size=settings.db_pool_max_size,
        timeout=settings.db_pool_timeout_seconds,  # wait for a free connection, then 503
        kwargs={"row_factory": dict_row},  # rows come back as dicts
        # Test each connection before handing it out, so a Postgres restart doesn't
        # leave dead connections in the pool.
        check=ConnectionPool.check_connection,
        open=True,
    )


def close_pool() -> None:
    global _pool
    with _pool_lock:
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
