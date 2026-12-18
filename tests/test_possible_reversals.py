"""Candidate links only. Repeated amounts must retain each possible pairing."""
from contextlib import closing
from datetime import date, timedelta
import sqlite3

import pytest

from cfor import common
from cfor.queries._possible_reversals import possible_reversals


SPEND = "Cash Expenditure"
RECEIPT = "Cash Contribution"
CHECK = "Lost or Returned Check"
REFUND = "Return or Refund of Contribution"
DAY = date(2024, 2, 29)


def create(conn):
    conn.executescript("""
        CREATE TABLE reports (
            TRAN_ID TEXT, FILER_ID TEXT, CONTRIBUTOR_PAYEE_COMMITTEE_ID TEXT,
            SUBTYPE TEXT, tran_date_iso TEXT, amount_num REAL, visible INTEGER
        );
        CREATE VIEW transactions AS SELECT * FROM reports WHERE visible = 1;
    """)


def add(conn, tid, kind, days=0, amount=1000, who="1", other="2", visible=1):
    conn.execute("INSERT INTO reports VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (tid, who, other, kind, (DAY + timedelta(days=days)).isoformat(), amount, visible))


@pytest.fixture
def db():
    with closing(sqlite3.connect(":memory:")) as conn:
        create(conn)
        conn.row_factory = sqlite3.Row
        yield conn


@pytest.mark.parametrize("cash,reverse", [(SPEND, CHECK), (RECEIPT, REFUND)])
def test_inclusive_dates_cents_filer_and_scope(db, cash, reverse):
    add(db, "1", cash, amount=1000.005)
    add(db, "2", reverse, 180, 1000.01)
    add(db, "3", reverse, 0, 1000.014)
    add(db, "4", reverse, 181, 1000.01)
    add(db, "5", reverse, -1, 1000.01)
    add(db, "6", reverse, 5, 1000)
    add(db, "7", reverse, 5, 1000.015)
    add(db, "8", reverse, 5, 1000.01, who="3")
    add(db, "9", reverse, 5, 1000.01, other="3")
    add(db, "10", reverse, 5, 1000.01, who="2", other="1")
    add(db, "11", reverse, 5, 1000.01, visible=0)
    add(db, "12", cash, amount=1000.01, visible=0)
    add(db, "13", "In-Kind Contribution", amount=1000.01)
    db.execute("PRAGMA query_only=ON")
    assert possible_reversals(db, [str(i) for i in range(1, 14)]) == {"1": ["3", "2"]}


def test_all_competing_records_and_direction_are_preserved(db):
    add(db, "1", SPEND)
    add(db, "2", SPEND, 1)
    add(db, "3", RECEIPT)
    add(db, "4", CHECK, 2)
    add(db, "5", REFUND, 2)
    add(db, "6", "Refunds and Rebates", 2)
    assert possible_reversals(db, ["1", "2", "3"]) == {"1": ["4"], "2": ["4"], "3": ["5"]}
    add(db, "7", CHECK, 1)
    assert possible_reversals(db, ["2", "2"] + ["unused"] * 2000) == {"2": ["7", "4"]}
    assert db.in_transaction


def test_missing_schema_incomplete_identity_and_zero_amount(db):
    for other in ("", " ", None, "1"):
        add(db, "10", SPEND, other=other)
        add(db, "11", CHECK, other=other)
    add(db, "12", SPEND, amount=0)
    add(db, "13", CHECK, amount=0)
    assert possible_reversals(db, ["10", "12"]) == {}
    db.execute("DROP VIEW transactions")
    assert possible_reversals(db, ["10"]) == {}
    db.execute("CREATE TABLE transactions (TRAN_ID TEXT, SUBTYPE TEXT)")
    assert possible_reversals(db, ["10"]) == {}


def test_immutable_cache_isolated_per_release(tmp_path, monkeypatch):
    for rid in ("3", "4"):
        path = tmp_path / f"test-{rid}.db"
        monkeypatch.setattr(common, "DB_PATH", path)
        with closing(sqlite3.connect(path)) as writer, writer:
            create(writer)
            add(writer, "1", RECEIPT)
            add(writer, rid, REFUND, 12)
        with closing(common.connect_ro()) as reader:
            assert possible_reversals(reader, []) == {}
            found = possible_reversals(reader, ["1"])
            assert found == {"1": [rid]}
            found["1"].clear()
        with closing(common.connect_ro()) as reader:
            assert possible_reversals(reader, ["1"]) == {"1": [rid]}
