"""Shared fixtures.

DB tests need Postgres at TEST_DATABASE_URL (see backend/README.md). Without one they are
skipped with a clear reason, unless CTRT_REQUIRE_DB=1 (set on the Linux CI leg), where a missing
database is a hard failure so tests can never silently vanish.
"""

import os

import psycopg
import pytest

from ctrt.config import Settings, get_settings
from ctrt.migrations.runner import MIGRATIONS_DIR, migrate
from dbutil import database_url, reset_schema

_REAL_MIGRATIONS = MIGRATIONS_DIR  # tests may monkeypatch runner.MIGRATIONS_DIR


@pytest.fixture(autouse=True)
def _fresh_settings(monkeypatch):
    """Settings are cached; give every test a clean slate and no ambient env.

    That includes a developer's ``backend/.env``: it holds a real (Neon) DATABASE_URL, and
    tests must never read it. Tests that want env values set them with monkeypatch.
    """
    for name in list(os.environ):
        if name in {n.upper() for n in Settings.model_fields}:
            monkeypatch.delenv(name)
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(scope="session")
def db_conn():
    """Session connection to a freshly migrated TEST_DATABASE_URL database."""
    url = database_url()
    try:
        conn = psycopg.connect(url, connect_timeout=3, application_name="ctrt-test")
    except psycopg.OperationalError as exc:
        if os.environ.get("CTRT_REQUIRE_DB") == "1":
            raise
        pytest.skip(f"no Postgres at TEST_DATABASE_URL, DB tests skipped ({exc})")
    try:
        reset_schema(conn)
        migrate(conn)
        yield conn
    finally:
        conn.close()


@pytest.fixture
def db(db_conn):
    """The migrated session connection, with each test rolled back."""
    db_conn.rollback()
    yield db_conn
    db_conn.rollback()


@pytest.fixture
def empty_db(db_conn):
    """Like ``db`` but the schema is empty and wiped again afterwards.

    For tests that commit (the migration runner). Restores the migrated schema at the end.
    """
    reset_schema(db_conn)
    yield db_conn
    reset_schema(db_conn)
    migrate(db_conn, _REAL_MIGRATIONS)
