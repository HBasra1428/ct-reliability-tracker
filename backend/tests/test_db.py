import pytest

from ctrt.db import connect, copy_rows, transaction
from dbutil import database_url


def test_connect_requires_database_url():
    with pytest.raises(RuntimeError, match="DATABASE_URL is not set"):
        connect()


def test_connect_sets_application_name_and_autocommit_off(db_conn):
    with connect("unit", url=database_url()) as conn:
        assert conn.autocommit is False
        assert conn.execute("show application_name").fetchone() == ("ctrt-unit",)


def test_copy_rows_and_transaction(db):
    with transaction(db) as cur:
        cur.execute("create temp table t (a int, b text) on commit drop")
        n = copy_rows(cur, "t", ["a", "b"], [(1, "x"), (2, None), (3, "z")])
        assert n == 3
        cur.execute("select a, b from t order by a")
        assert cur.fetchall() == [(1, "x"), (2, None), (3, "z")]


def test_transaction_rolls_back_on_error(db_conn):
    db_conn.rollback()
    db_conn.execute("create temp table t_rb (a int)")
    db_conn.commit()
    with pytest.raises(ZeroDivisionError), transaction(db_conn) as cur:
        cur.execute("insert into t_rb values (1)")
        _ = 1 / 0
    assert db_conn.execute("select count(*) from t_rb").fetchone() == (0,)
    db_conn.rollback()


def test_transaction_commits_when_connection_is_idle(db_conn):
    db_conn.rollback()
    db_conn.execute("create temp table t_ok (a int)")
    db_conn.commit()
    with transaction(db_conn) as cur:
        cur.execute("insert into t_ok values (1)")
    db_conn.rollback()  # would undo it if transaction() had not committed
    assert db_conn.execute("select count(*) from t_ok").fetchone() == (1,)
    db_conn.rollback()
