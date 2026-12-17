"""SQL for customers and merchants.

Transactions refer to customers and merchants by the client's own ids (e.g. "USER501").
The first time we see an id we create the row; after that we reuse it.
"""

from typing import Any

from psycopg import Connection, sql


def _get_or_create(conn: Connection[dict[str, Any]], table: str, external_id: str) -> int:
    """Return the internal id for `external_id` in `table`, creating the row if needed.

    Safe under concurrency, without locking an existing row:
    1. A plain SELECT. Almost every request is from a customer and merchant we have seen
       before, so this one round trip is usually all it takes.
    2. Not found: `INSERT ... ON CONFLICT DO NOTHING RETURNING id` returns the id if we
       created it. If another transaction is inserting the same id right now, Postgres
       makes us wait for it to finish, and then we do nothing.
    3. Still nothing: that other transaction committed the row, so SELECT finds it now.

    Inserting first would also be correct, but costs two round trips for every repeat
    customer (the insert that does nothing, then the select). See docs/performance.md.

    `table` is always one of our own constants, never user input, and is quoted with
    sql.Identifier anyway.
    """
    params = {"external_id": external_id}
    ident = sql.Identifier(table)
    select = sql.SQL("SELECT id FROM {} WHERE external_id = %(external_id)s").format(ident)
    row = conn.execute(select, params).fetchone()
    if row is not None:
        return int(row["id"])
    row = conn.execute(
        sql.SQL(
            "INSERT INTO {} (external_id) VALUES (%(external_id)s) "
            "ON CONFLICT (external_id) DO NOTHING RETURNING id"
        ).format(ident),
        params,
    ).fetchone()
    if row is None:
        row = conn.execute(select, params).fetchone()
    assert row is not None
    return int(row["id"])


class CustomerRepository:
    def __init__(self, conn: Connection[dict[str, Any]]):
        self.conn = conn

    def get_or_create(self, external_id: str) -> int:
        return _get_or_create(self.conn, "customers", external_id)


class MerchantRepository:
    def __init__(self, conn: Connection[dict[str, Any]]):
        self.conn = conn

    def get_or_create(self, external_id: str) -> int:
        return _get_or_create(self.conn, "merchants", external_id)
