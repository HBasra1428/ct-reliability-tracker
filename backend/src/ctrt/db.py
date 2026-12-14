"""Postgres helpers: sync psycopg 3, no ORM. Write SQL."""

from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager

import psycopg
from psycopg import sql

from ctrt.config import get_settings


def connect(component: str = "cli", url: str | None = None) -> psycopg.Connection:
    """Open a connection from ``DATABASE_URL`` (or ``url``). Autocommit is off.

    ``application_name`` is ``ctrt-<component>`` (visible in pg_stat_activity).
    """
    url = url or get_settings().database_url
    if not url:
        raise RuntimeError("DATABASE_URL is not set (put it in the environment or backend/.env)")
    return psycopg.connect(url, autocommit=False, application_name=f"ctrt-{component}")


@contextmanager
def transaction(conn: psycopg.Connection) -> Iterator[psycopg.Cursor]:
    """Yield a cursor; commit on success, roll back on error.

    If ``conn`` is already inside a transaction (it ran a statement and has not committed),
    this block is a savepoint instead and the outer transaction decides. That is what lets the
    tests wrap everything in one rolled-back transaction.
    """
    with conn.transaction(), conn.cursor() as cur:
        yield cur


def copy_rows(
    cur: psycopg.Cursor, table: str, columns: Sequence[str], rows: Iterable[Sequence]
) -> int:
    """Bulk-load ``rows`` into ``table`` with COPY ... FROM STDIN. Returns the row count."""
    stmt = sql.SQL("COPY {} ({}) FROM STDIN").format(
        sql.Identifier(*table.split(".")),
        sql.SQL(", ").join(map(sql.Identifier, columns)),
    )
    n = 0
    with cur.copy(stmt) as copy:
        for row in rows:
            copy.write_row(row)
            n += 1
    return n
