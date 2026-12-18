"""Cash reconciliation parity, conservation, ambiguity and database lifetime."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import sqlite3
from threading import Barrier

import pytest
from cfor import common
from cfor.cash_ledger import prepare_ledger
from test_committee_reconciliation import db, populate, query


@pytest.mark.parametrize("role,opposite,part_key", [
    ("source", "target", "expenditure"), ("target", "source", "contribution"),
])
def test_split_groups_include_both_sides_and_crossing_boundaries(db, role, opposite, part_key):
    populate(db, [
        ("11", "2024-12-26", "1", "2", 99.91, role),
        ("12", "2024-12-30", "1", "2", 200.09, role),
        ("13", "2025-01-02", "1", "2", 300, opposite),
        ("14", "2025-01-03", "2", "1", 300, "source"),
    ])
    row, = query(match_status="combined", max_rows="1")
    assert row[f"{part_key}_parts"] == "99.91, 200.09"
    assert row[f"{part_key}_transaction_id"] == "11, 12"
    assert row["expenditure_amount"] == row["contribution_amount"] == "300.00"
    assert row["date_difference_days"] == 7
    assert "outside" in row["explanation"]
    assert query(match_status="combined", date_tolerance="6") == []
    assert [r["expenditure_transaction_id"] for r in query(match_status="unmatched")] == ["14"]
    with closing(common.connect_ro()) as conn:
        prepare_ledger(conn)
        assert conn.execute("""SELECT evidence_ids, amount, source_total, target_total,
            first_date, last_date, corroborated_by_other_committee FROM cfor_cash_flows
            WHERE match_status='combined'""").fetchall() == [
                ("11,12,13", 300, 300, 300, "2024-12-26", "2025-01-02", 0)]
        assert conn.execute("SELECT COUNT(DISTINCT transaction_id) FROM cfor_cash_members").fetchone() == (4,)


def test_competing_combinations_never_reuse_a_report(db):
    populate(db, [
        ("1", "2025-01-31", "1", "2", 2000, "target"),
        ("2", "2025-02-02", "1", "2", 1000, "source"),
        ("3", "2025-02-03", "1", "2", 1000, "source"),
        ("4", "2025-02-04", "1", "2", 1000, "source"),
    ])
    assert not query(match_status="combined")
    assert len(query(match_status="ambiguous")) == 1
    with closing(common.connect_ro()) as conn:
        prepare_ledger(conn)
        assert conn.execute("""SELECT match_status, count(*), sum(corroborated_by_other_committee)
            FROM cfor_cash_flows GROUP BY 1""").fetchall() == [("ambiguous", 4, 0)]


def test_direct_pair_takes_priority_over_alternative_splits(db):
    populate(db, [
        ("1", "2025-01-01", "1", "2", 2000, "target"),
        ("2", "2025-01-01", "1", "2", 1250, "source"),
        ("3", "2025-01-02", "1", "2", 750, "source"),
        ("4", "2025-01-03", "1", "2", 1250, "target"),
    ])
    pair, = query(match_status="possible")
    assert pair["expenditure_transaction_id"] == "2"
    assert pair["contribution_transaction_id"] == "4"
    assert not query(match_status="combined")
    assert len(query(match_status="ambiguous")) == 2


def test_cents_dates_and_eligibility(db):
    populate(db, [
        ("1", "2025-01-01", "1", "2", 1000, "source"),
        ("2", "2025-01-09", "1", "2", 1000, "source"),
        ("3", "2025-01-04", "1", "2", 2000, "target"),
        ("4", "2025-01-04", "2", "3", 2000.01, "target"),
        ("5", "2025-01-04", "2", "3", 1000, "source"),
        ("6", "2025-01-04", "2", "3", 1000, "source"),
        ("7", "2025-01-04", "2", "99", 1000, "source"),
        ("8", "2025-01-04", "3", "2", 1000, "source"),
    ])
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("UPDATE committee_money_edges SET subtype='In-Kind Contribution' WHERE transaction_id='8'")
    assert not query(match_status="combined")
    assert len(query(match_status="combined", date_tolerance="8")) == 1
    assert len(query(match_status="unmatched")) == 6
    assert len(query(match_status="cannot_evaluate")) == 1


def test_snapshot_shared_by_threads_and_replaced_on_file_change(db, monkeypatch):
    from cfor import cash_ledger
    populate(db, [
        ("1", "2025-02-03", "1", "2", 1000, "source"),
        ("2", "2025-02-03", "1", "2", 1000, "source"),
        ("3", "2025-02-03", "1", "2", 2000, "target"),
    ])
    stamp = db.stat().st_mtime_ns
    builds = []
    build = cash_ledger._build

    def record(*args):
        builds.append(1)
        return build(*args)

    monkeypatch.setattr(cash_ledger, "_build", record)
    gate = Barrier(4)

    def run(_):
        with closing(common.connect_ro()) as conn:
            gate.wait(timeout=10)
            prepare_ledger(conn)
            prepare_ledger(conn)
            with pytest.raises(sqlite3.OperationalError):
                conn.execute("UPDATE committee_money_edges SET amount=0")
            return conn.execute("""SELECT amount,amount_frequency,source_count,match_status
                FROM cfor_cash_flows""").fetchall()

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(run, range(4))) == [[(2000, 1, 1, "combined")]] * 4
    assert db.stat().st_mtime_ns == stamp
    with closing(sqlite3.connect(db)) as conn, conn:
        if not conn.execute("SELECT sqlite_compileoption_used('OMIT_SHARED_CACHE')").fetchone()[0]:
            assert len(builds) == 1
        conn.execute("DELETE FROM committee_money_edges WHERE transaction_id='3'")
    # Avoid reliance on coarse file timestamp precision on CI filesystems.
    import os
    os.utime(db, ns=(stamp,stamp+2_000_000_000))
    with closing(common.connect_ro()) as conn:
        prepare_ledger(conn)
        assert conn.execute("SELECT amount,amount_frequency,source_count FROM cfor_cash_flows").fetchall() == [
            (1000,2,2), (1000,2,2)]


def test_plain_connections_are_isolated_and_no_commit(db):
    populate(db, [("7", "2025-01-01", "1", "2", 90, "source")])
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("UPDATE committee_money_edges SET amount=35")
        prepare_ledger(conn)
        assert conn.execute("SELECT amount FROM cfor_cash_flows").fetchone() == (35,)
        conn.rollback()
        assert conn.execute("SELECT amount FROM committee_money_edges").fetchone() == (90,)
    with closing(common.connect_ro()) as conn:
        prepare_ledger(conn)
        assert conn.execute("SELECT amount FROM cfor_cash_flows").fetchone() == (90,)
