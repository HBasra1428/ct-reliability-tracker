"""Helpers shared by the DB tests (kept out of conftest so tests can import them)."""

import os

import psycopg

DEFAULT_TEST_URL = "postgresql://postgres:postgres@localhost:5432/ctrt_test"


def database_url() -> str:
    return os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_URL)


def reset_schema(conn: psycopg.Connection) -> None:
    """Drop and recreate ``public``. Refuses unless the database name contains 'test'."""
    dbname = conn.info.dbname
    if "test" not in dbname:
        raise RuntimeError(f"refusing to wipe database {dbname!r}: name must contain 'test'")
    conn.rollback()
    conn.execute("drop schema if exists public cascade")
    conn.execute("create schema public")
    conn.commit()
