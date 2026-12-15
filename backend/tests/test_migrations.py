import threading
import time

import pytest

from ctrt.cli import main
from ctrt.migrations import runner
from ctrt.migrations.runner import LOCK_KEY, ChecksumMismatch, migrate, status
from dbutil import database_url

SQL_A = "create table a (x int);\ncreate index a_x on a (x);\n"
SQL_B = "create table b (y int);\n"


def write(dirpath, name, text):
    (dirpath / name).write_text(text, newline="")
    return dirpath / name


def tables(conn):
    rows = conn.execute(
        "select table_name from information_schema.tables where table_schema = 'public'"
    ).fetchall()
    conn.rollback()
    return {r[0] for r in rows}


def test_load_migrations_ignores_non_matching_files_and_sorts(tmp_path):
    write(tmp_path, "0002_b.sql", SQL_B)
    write(tmp_path, "0001_a.sql", SQL_A)
    write(tmp_path, "notes.sql", "select 1;")
    write(tmp_path, "0003_c.txt", "x")
    assert [m.version for m in runner.load_migrations(tmp_path)] == ["0001_a", "0002_b"]


def test_checksum_ignores_line_endings(tmp_path):
    write(tmp_path, "0001_a.sql", "select 1;\nselect 2;\n")
    lf = runner.load_migrations(tmp_path)[0].checksum
    write(tmp_path, "0001_a.sql", "select 1;\r\nselect 2;\r\n")
    assert runner.load_migrations(tmp_path)[0].checksum == lf


def test_real_migrations_apply_to_empty_db_and_rerun_is_a_noop(empty_db):
    assert tables(empty_db) == set()
    applied = migrate(empty_db)
    expected = sorted(p.stem for p in runner.MIGRATIONS_DIR.glob("[0-9][0-9][0-9][0-9]_*.sql"))
    assert applied == expected  # every migration file, in order
    assert expected[0] == "0001_init" and len(expected) >= 3
    assert "observation" in tables(empty_db)
    assert migrate(empty_db) == []


def test_applies_in_order_one_transaction_each(empty_db, tmp_path):
    write(tmp_path, "0002_b.sql", SQL_B)
    write(
        tmp_path,
        "0001_a.sql",
        "create table schema_migrations (version text primary key,"
        " checksum text not null, applied_at timestamptz not null default now());\n" + SQL_A,
    )
    assert migrate(empty_db, tmp_path) == ["0001_a", "0002_b"]
    assert status(empty_db, tmp_path) == [("0001_a", "applied"), ("0002_b", "applied")]


def test_failing_migration_rolls_back_and_is_not_recorded(empty_db, tmp_path):
    migrate(empty_db)
    write(tmp_path, "0001_init.sql", (runner.MIGRATIONS_DIR / "0001_init.sql").read_text())
    write(tmp_path, "0002_ok.sql", SQL_A)
    write(tmp_path, "0003_bad.sql", "create table c (z int);\nselect 1/0;\n")
    with pytest.raises(Exception, match="division by zero"):
        migrate(empty_db, tmp_path)
    assert "a" in tables(empty_db)  # 0002 committed on its own
    assert "c" not in tables(empty_db)  # 0003 rolled back entirely
    assert status(empty_db, tmp_path)[-1] == ("0003_bad", "pending")


def test_refuses_to_run_when_an_applied_file_changed(empty_db, tmp_path):
    first = (runner.MIGRATIONS_DIR / "0001_init.sql").read_text()
    write(tmp_path, "0001_init.sql", first)
    assert migrate(empty_db, tmp_path) == ["0001_init"]
    write(tmp_path, "0001_init.sql", first + "\ncreate table sneaky (a int);\n")
    write(tmp_path, "0002_new.sql", SQL_B)
    with pytest.raises(ChecksumMismatch, match="0001_init"):
        migrate(empty_db, tmp_path)
    assert "b" not in tables(empty_db)  # nothing new applied after a mismatch
    assert status(empty_db, tmp_path)[0] == ("0001_init", "CHANGED")


def test_lock_is_released_after_a_run(empty_db):
    import psycopg

    migrate(empty_db)
    with psycopg.connect(database_url()) as other:
        assert other.execute("select pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone() == (True,)
        other.execute("select pg_advisory_unlock(%s)", (LOCK_KEY,))


def test_second_runner_waits_for_the_lock(empty_db):
    import psycopg

    results = []

    def run_second():
        with psycopg.connect(database_url()) as conn:
            results.append(migrate(conn))

    with psycopg.connect(database_url()) as holder:
        holder.execute("select pg_advisory_lock(%s)", (LOCK_KEY,))
        holder.commit()
        thread = threading.Thread(target=run_second)
        thread.start()
        time.sleep(0.7)
        assert thread.is_alive(), "runner did not wait for the advisory lock"
        assert tables(empty_db) == set()
        holder.execute("select pg_advisory_unlock(%s)", (LOCK_KEY,))
        holder.commit()
        thread.join(timeout=15)
    expected = sorted(p.stem for p in runner.MIGRATIONS_DIR.glob("[0-9][0-9][0-9][0-9]_*.sql"))
    assert results == [expected]


def test_cli_migrate_and_status(empty_db, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", database_url())
    assert main(["migrate", "--status"]) == 0
    assert "pending  0001_init" in capsys.readouterr().out
    assert main(["migrate"]) == 0
    assert "applied: 0001_init" in capsys.readouterr().out
    assert main(["migrate"]) == 0
    assert "nothing to apply" in capsys.readouterr().out
    assert main(["migrate", "--status"]) == 0
    assert "applied  0001_init" in capsys.readouterr().out


def test_cli_migrate_reports_changed_file(empty_db, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("DATABASE_URL", database_url())
    first = (runner.MIGRATIONS_DIR / "0001_init.sql").read_text()
    write(tmp_path, "0001_init.sql", first)
    monkeypatch.setattr(runner, "MIGRATIONS_DIR", tmp_path)
    assert main(["migrate"]) == 0
    write(tmp_path, "0001_init.sql", first + "-- edited\n")
    assert main(["migrate"]) == 1
    assert "0001_init" in capsys.readouterr().out
    assert main(["migrate", "--status"]) == 1


def test_zone_rules_agree_between_postgres_and_python(db):
    runner.check_zone_rules(db)  # passes: this container's tz data matches the pinned tzdata


def test_zone_rules_mismatch_names_the_dates(db):
    from datetime import date

    from ctrt.migrations.runner import ZoneRulesMismatch, _python_offset

    def wrong_in_summer(day):  # pretend Python still believes in Alberta DST (UTC-7 in winter)
        return (
            -7 * 3600
            if day == date(2026, 12, 14) or day == date(2027, 1, 15)
            else _python_offset(day)
        )

    with pytest.raises(ZoneRulesMismatch, match=r"2026-12-14.*2027-01-15"):
        runner.check_zone_rules(db, python_offset=wrong_in_summer)


def test_cli_migrate_fails_on_zone_mismatch(empty_db, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", database_url())
    monkeypatch.setattr(runner, "_python_offset", lambda day: 0)
    assert main(["migrate"]) == 1
    assert "disagree about America/Edmonton" in capsys.readouterr().out
    assert main(["migrate", "--status"]) == 1
