"""Numbered-SQL migration runner. ``ctrt migrate`` / ``ctrt migrate --status``.

* Applies ``NNNN_*.sql`` files in lexical order, each in its own transaction.
* Records ``version`` (the file stem) and a sha256 ``checksum`` in ``schema_migrations``.
* Refuses to run if an already-applied file has changed.
* Holds a Postgres advisory lock so two runners cannot race.
"""

import argparse
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

import psycopg

from ctrt.db import connect

MIGRATIONS_DIR = Path(__file__).resolve().parent
LOCK_KEY = 7_424_001  # arbitrary, fixed: pg_advisory_lock(LOCK_KEY)
_NAME = re.compile(r"^\d{4}_.+\.sql$")


class ChecksumMismatch(RuntimeError):
    """An applied migration file was edited. Add a new numbered file instead."""


@dataclass(frozen=True)
class Migration:
    version: str
    checksum: str
    sql: str


def load_migrations(directory: Path | None = None) -> list[Migration]:
    out = []
    directory = directory or MIGRATIONS_DIR
    for path in sorted(p for p in directory.glob("*.sql") if _NAME.match(p.name)):
        raw = path.read_bytes().replace(b"\r\n", b"\n")  # same hash on any checkout
        out.append(Migration(path.stem, hashlib.sha256(raw).hexdigest(), raw.decode("utf-8")))
    return out


def _applied(conn: psycopg.Connection) -> dict[str, str]:
    """version -> checksum. Empty before 0001 has created schema_migrations."""
    if conn.execute("select to_regclass('schema_migrations')").fetchone()[0] is None:
        return {}
    return dict(conn.execute("select version, checksum from schema_migrations").fetchall())


def status(conn: psycopg.Connection, directory: Path | None = None) -> list[tuple[str, str]]:
    """(version, state) for every file; state is applied | pending | CHANGED. Read-only."""
    applied = _applied(conn)
    conn.rollback()
    rows = []
    for m in load_migrations(directory):
        if m.version not in applied:
            rows.append((m.version, "pending"))
        else:
            rows.append((m.version, "applied" if applied[m.version] == m.checksum else "CHANGED"))
    return rows


def migrate(conn: psycopg.Connection, directory: Path | None = None) -> list[str]:
    """Apply pending migrations; return the versions applied. Raises ChecksumMismatch."""
    conn.execute("select pg_advisory_lock(%s)", (LOCK_KEY,))
    conn.commit()
    try:
        applied = _applied(conn)
        conn.rollback()
        migrations = load_migrations(directory)
        for m in migrations:
            if m.version in applied and applied[m.version] != m.checksum:
                raise ChecksumMismatch(
                    f"migration {m.version} was already applied but its file has changed "
                    f"(applied sha256 {applied[m.version][:12]}, file {m.checksum[:12]}). "
                    "Never edit an applied migration: add a new numbered file instead."
                )
        done = []
        for m in migrations:
            if m.version in applied:
                continue
            try:
                conn.execute(m.sql)  # no params, so multi-statement scripts are fine
                conn.execute(
                    "insert into schema_migrations (version, checksum) values (%s, %s)",
                    (m.version, m.checksum),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            done.append(m.version)
        return done
    finally:
        conn.rollback()
        conn.execute("select pg_advisory_unlock(%s)", (LOCK_KEY,))
        conn.commit()


def _cmd_migrate(args: argparse.Namespace) -> int:
    with connect("migrate") as conn:
        if args.status:
            rows = status(conn)
            for version, state in rows:
                print(f"{state:8} {version}")
            return 1 if any(state == "CHANGED" for _, state in rows) else 0
        try:
            done = migrate(conn)
        except ChecksumMismatch as exc:
            print(f"error: {exc}")
            return 1
        print("applied: " + ", ".join(done) if done else "nothing to apply")
        return 0


def register(subparsers) -> None:
    p = subparsers.add_parser("migrate", help="apply pending SQL migrations")
    p.add_argument("--status", action="store_true", help="list migrations and their state")
    p.set_defaults(func=_cmd_migrate)
