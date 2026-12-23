"""Recipient rankings must reconcile to the underlying receipt and transfer reports."""

import sqlite3
from contextlib import closing

import pytest

from cfor import common
from cfor.queries import outside_money as module
from test_outside_money import PERIOD, load, rows, tx


RANK = dict(PERIOD, view="ranking", committee_type="PAC", prior_min="10000", prior_pct="25")


def register(*ids):
    with closing(sqlite3.connect(common.DB_PATH)) as db, db:
        db.executescript("""
            CREATE TABLE committee_statements (
                committee_id TEXT, committee_type TEXT, status TEXT, statement_type TEXT,
                effective_at TEXT, expiration_at TEXT, election TEXT, office_district_position TEXT
            );
        """)
        db.executemany("""
            INSERT INTO committee_statements VALUES
                (?, 'PAC', 'Approved', 'Original', '2024-01-01', NULL, NULL, NULL)
        """, [(i,) for i in ids])


def test_ranking_separates_receipts_and_qualifying_transfers_without_multiplying_either():
    load(
        # Exact thresholds, a qualifying sender and two distinct near misses.
        tx(1, 10000, "WA", filer="20", day="2024-01-01"),
        tx(2, 30000, None, filer="20", day="2024-01-01"),
        tx(3, 15000, "NY", filer="21", day="2024-01-01"),
        tx(4, 10000, "NY", filer="22", day="2024-01-01"),
        tx(5, 30000.01, None, filer="22", day="2024-01-01"),
        tx(6, 9999.99, "DC", filer="23", day="2024-01-01"),
        # Same-day, later and out-of-window receipts cannot qualify a transfer.
        tx(7, 20000, "NY", filer="24"),
        tx(8, 20000, "NY", filer="25", day="2024-01-11"),
        tx(9, 20000, "NY", filer="26", day="2023-12-31"),
        tx(10, 900, "OR", sender="20", current=False),
        tx(11, 100, "OR", sender="20", original=10, status="Amended"),
        tx(12, 100, "OR", sender="20"),
        tx(13, 100.01, "OR", sender="21"),
        tx(14, 100, "OR", sender="22"),
        tx(15, 100, "OR", sender="23"),
        tx(16, 100, "OR", sender="24"),
        tx(17, 100, "OR", sender="25"),
        tx(18, 100, "OR", sender="26"),
        tx(19, 100, "OR", sender="10"),
        tx(20, 100, "CA", sender="20"),
        tx(21, 80, "NY"),
        tx(22, 100, "WA", sender="20", misc=True),
        tx(23, 100, "OR", sender="20", subtype="In-Kind Contribution"),
    )
    register("10")
    [item] = rows(**RANK)
    assert (item["outside"], item["receipts"], item["unknown"], item["total"]) == (
        "180.00", 2, "100.00", "1180.01"
    )
    assert (item["linked"], item["transfers"], item["senders"]) == ("300.01", 3, 2)
    assert item["outside_pct"] == "15.25"
    direct = rows(**dict(RANK, view="receipts", filer_ids="10"))
    trails = rows(**dict(RANK, view="trails", filer_ids="10"))
    assert {r["transaction_id"] for r in direct} == {"20", "21"}
    assert {r["transaction_id"] for r in trails} == {"11", "12", "13"}


def test_sort_scope_counts_and_preview_limit_do_not_hide_transfer_only_recipients():
    load(
        tx(1, 10000, "WA", filer="20", day="2024-01-01"),
        tx(2, 100, "NY", filer="11"),
        tx(3, 100, "OR", filer="11", sender="20"),
        tx(4, 100, "NY"),
        tx(5, 100, "OR"),
        tx(6, 5, "CA", filer="12"),
        tx(7, 500, "OR", filer="13", sender="20"),
        tx(8, 50, "OR", filer="14"),
    )
    register("10", "11", "12", "13", "14")
    assert [(r["rank"], r["filer_id"]) for r in rows(**RANK)] == [(1, "10"), (2, "11"), (3, "12")]
    assert [r["filer_id"] for r in rows(**RANK, sort="share")] == ["12", "10", "11"]
    linked = dict(RANK, sort="linked")
    assert [(r["rank"], r["filer_id"]) for r in rows(**linked)] == [(1, "13"), (2, "11")]
    _, [first], summary = module.report(linked, 1)
    assert (first["filer_id"], first["linked"], first["outside"]) == ("13", "500.00", "0.00")
    assert (summary["recipients"], summary["matched"], summary["direct_count"],
            summary["linked_count"]) == (5, 2, 3, 2)
    _, selected, summary = module.report(dict(linked, filer_ids="14,11,14"), 10)
    assert summary["matched"] == 2
    assert [r["linked"] for r in selected] == ["100.00", "0.00"]
    _, empty, summary = module.report(dict(linked, filer_ids="999"), 10)
    assert empty == []
    assert summary["recipients"] == summary["direct_count"] == summary["linked_count"] == 0


def test_ranking_combines_names_and_applies_pac_status_on_each_receipt_day():
    load(
        tx(1, 500, "WA", day="2024-01-01"),
        tx(2, 50, "CA", day="2024-01-10"),
        tx(3, 150, "OR", day="2024-01-11"),
    )
    register("10")
    with closing(sqlite3.connect(common.DB_PATH)) as db, db:
        db.execute("UPDATE transactions_all SET filer='New name' WHERE tran_id='3'")
        db.executescript("""
            UPDATE committee_statements SET committee_type='CC';
            INSERT INTO committee_statements VALUES
                ('10', 'PAC', 'Approved', 'Amendment', '2024-01-10 13:00', NULL, NULL, NULL);
        """)
    [pac] = rows(**RANK)
    assert (pac["recipient"], pac["names_reported"]) == ("New name", 2)
    assert (pac["outside"], pac["total"], pac["outside_pct"]) == ("50.00", "200.00", "25.00")
    [candidate] = rows(**dict(RANK, committee_type="CC"))
    assert candidate["outside"] == "500.00"
    [combined] = rows(**dict(RANK, committee_type=""))
    assert combined["total"] == "700.00"


def test_transfer_screen_requires_outside_funding_and_recomputes_for_new_thresholds():
    load(
        tx(1, 100, "NY", filer="20", day="2024-01-01"),
        tx(2, 300, None, filer="20", day="2024-01-01"),
        tx(3, 50, "OR", sender="20"),
        tx(4, 75, "OR", sender="99"),
    )
    register("10")
    form = dict(view="ranking", sort="linked")
    assert rows(**form) == []
    [by_share] = rows(**form, prior_min="", prior_pct="25")
    [by_amount] = rows(**form, prior_min="100", prior_pct="0")
    assert by_share["linked"] == by_amount["linked"] == "50.00"
    assert rows(**form, prior_min="100", prior_pct="25.01") == []
    with pytest.raises(ValueError, match="threshold"):
        rows(**form, prior_min="0", prior_pct="")
