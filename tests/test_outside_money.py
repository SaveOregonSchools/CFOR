"""Exercise the Outside Money reports on disposable campaign data."""

import json
import sqlite3
from contextlib import closing

import pytest

from cfor import common
from cfor.queries import outside_money as module


PERIOD = {"start_date": "2024-01-01", "end_date": "2024-02-29"}


def tx(number, amount, state, *, filer="10", day="2024-01-10", name="Example",
       kind="Individual", sender=None, country="United States", misc=False,
       subtype="Cash Contribution", original=None, status="Original", current=True,
       complete=True, city=None):
    return (
        str(number), str(original or number), day, day, status, filer, f"Committee {filer}",
        sender, name, kind, city, state, country, misc, amount, subtype, current, complete,
    )


def load(*transactions):
    # conftest binds DB_PATH to a fresh temporary directory for every test.
    with closing(sqlite3.connect(common.DB_PATH)) as db, db:
        db.executescript("""
            CREATE TABLE transactions_all (
                tran_id TEXT PRIMARY KEY, original_id TEXT, tran_date_iso TEXT,
                filed_date_iso TEXT, tran_status TEXT, filer_id TEXT, filer TEXT,
                contributor_payee_committee_id TEXT, contributor_payee TEXT, book_type TEXT,
                city TEXT, state TEXT, source_country TEXT, is_misc_transaction INTEGER,
                amount_num REAL, subtype TEXT, is_current_version INTEGER, is_complete INTEGER
            );
            CREATE VIEW transactions AS
                SELECT *, lower(filer) AS filer_norm FROM transactions_all
                WHERE is_current_version AND is_complete AND tran_status <> 'Deleted';
        """)
        db.executemany("INSERT INTO transactions_all VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       transactions)


def rows(**filters):
    headers, results = module.run({**PERIOD, **filters})
    return [dict(zip(headers, row, strict=True)) for row in results]


def test_report_reconciles_location_buckets_and_unknowns_in_integer_cents():
    load(
        tx(1, 25.10, "OR"),
        tx(2, 10.29, "ny", country=None),
        tx(3, 0.01, "NY"),
        tx(4, 9.60, "DC"),
        tx(5, 5, None, country="Puerto Rico"),
        tx(6, 10, "BC", country="Canada", day="2024-02-29"),
        tx(7, 9, None),
        tx(8, 8, "ZZ"),
        tx(9, 7, "OR", country="Canada"),
        tx(10, 10, "CA", misc=True),
        tx(11, 6, None, country="Unknown"),
    )
    _, [row], report = module.report(PERIOD, 1)
    assert (report["total"], report["outside"], report["other_us"], report["international"],
            report["oregon"], report["unknown"]) == (10000, 3490, 2490, 1000, 2510, 4000)
    assert report["states"] == {
        "NY": {"count": 2, "cents": 1030}, "DC": {"count": 1, "cents": 960},
        "PR": {"count": 1, "cents": 500}, "OR": {"count": 1, "cents": 2510},
    }
    assert [(m["month"], m["total"], m["outside"]) for m in report["months"]] == [
        ("2024-01", 9000, 2490), ("2024-02", 1000, 1000),
    ]
    assert (row["total"], row["selected"], row["outside_pct"]) == ("100.00", "34.90", "34.90")
    assert (row["receipts"], row["all_receipts"]) == (5, 11)
    assert {r["transaction_id"] for r in rows(view="receipts", region="unknown")} == {
        "7", "8", "9", "10", "11",
    }
    assert {r["place"] for r in rows(view="geography", region="domestic")} == {"DC", "PR", "NY"}
    [foreign] = rows(view="geography", region="international")
    assert (foreign["place"], foreign["selected"]) == ("International · Canada", "10.00")


def test_source_drill_preserves_denominator_and_distinguishes_same_named_contributors():
    load(
        tx(1, 10.29, "CA", name="Union", kind="Political Committee", sender="20", city="Arcata"),
        tx(2, 0.01, "CA", name="Union", kind="Political Committee", sender="20", city="Davis"),
        tx(3, 20, "CA", name="Union", kind="Political Committee", sender="21", city="Davis"),
        tx(4, 5, "NV", name="Union", kind="Political Committee", sender="20"),
        tx(5, 4, "CA", name="Union", kind="Labor Organization"),
        tx(6, 30, "CA", name="Union West", kind="Political Committee", sender="20"),
        tx(7, 30.70, None, misc=True),
    )
    [selected] = rows(region="CA", contributor="union", book_type="Political Committee")
    assert (selected["selected"], selected["total"]) == ("60.30", "100.00")
    source = json.dumps(["source", "20", "Union", "Political Committee", "CA"])
    scoped = module.navigate({"drill": json.dumps({"view": "recipients", "focus": source})})
    [exact] = rows(**scoped)
    assert (exact["selected"], exact["selected_pct"], exact["total"]) == ("10.30", "10.30", "100.00")
    assert (exact["outside"], exact["unknown"]) == ("69.30", "30.70")
    assert [r["transaction_id"] for r in rows(view="receipts", focus=scoped["focus"])] == ["1", "2"]
    city = json.dumps(["city", "Davis", "CA"])
    narrow = module.navigate(dict(scoped, drill=json.dumps({"view": "receipts", "focus": city})))
    [receipt] = rows(**narrow)
    assert receipt["transaction_id"] == "2" and receipt["amount"] == "0.01"


def test_current_cash_only_even_when_history_is_requested_and_in_kind_is_separate():
    load(
        tx(1, 100, "CA", current=False),
        tx(2, 1.01, "CA", original=1, status="Amended"),
        tx(3, 200, "CA", current=False),
        tx(4, 200, "CA", original=3, status="Deleted"),
        tx(5, 300, "CA", complete=False),
        tx(6, 400, "CA", subtype="Cash Expenditure"),
        tx(7, 500, "CA", subtype="Return or Refund of Contribution"),
        tx(8, 600, "CA", subtype="Loan Received (Non-Exempt)"),
        tx(9, 700, "CA", subtype="Pledge of Cash"),
        tx(10, 0, "CA"),
        tx(11, -1, "CA"),
        tx(12, 55.55, "CA", subtype="In-Kind Contribution"),
    )
    [receipt] = rows(view="receipts", record_scope="all")
    assert (receipt["transaction_id"], receipt["original_id"], receipt["status"],
            receipt["amount"]) == ("2", "1", "Amended", "1.01")
    [in_kind] = rows(subtype="In-Kind Contribution")
    assert (in_kind["total"], in_kind["all_receipts"]) == ("55.55", 1)
    with pytest.raises(ValueError):
        rows(subtype="Cash Expenditure")


def test_ranking_applies_exact_thresholds_before_preview_and_preserves_overview():
    load(
        tx(1, 40, "WA"), tx(2, 60.01, "OR"),
        tx(3, 20, "WA", filer="20"), tx(4, 30, None, filer="20"),
        tx(5, 3, "WA", filer="30"), tx(6, 5, "WA", filer="30"),
        tx(7, 15, "OR", filer="40"),
    )
    assert [r["filer_id"] for r in rows()] == ["10", "20", "30"]
    assert [r["filer_id"] for r in rows(sort="share")] == ["30", "20", "10"]
    assert rows(sort="count")[0]["filer_id"] == "30"
    # 40 / 100.01 displays 40.00%, but is strictly below the 40% threshold.
    form = dict(PERIOD, min_pct="40", min_amount="20.00")
    headers, preview = module.preview(form, 1)
    assert [dict(zip(headers, r))["filer_id"] for r in preview] == ["20"]
    assert rows(min_pct="40", min_amount="20.01") == []
    _, [recipient], report = module.report(form, 1)
    assert recipient["filer_id"] == "20"
    assert (report["total"], report["selected"], report["all_receipts"]) == (17301, 6800, 7)
    [local] = rows(filer_ids="40")
    assert (local["selected"], local["total"]) == ("0.00", "15.00")


def test_one_filer_with_two_names_shows_latest_and_keeps_both_receipts_by_id():
    load(tx(1, 50, "CA"), tx(2, 150, "OR", day="2024-02-01"))
    with closing(sqlite3.connect(common.DB_PATH)) as db, db:
        db.execute("UPDATE transactions_all SET filer='A new name' WHERE tran_id='2'")
    [combined] = rows(filer_ids="10")
    assert combined["names_reported"] == 2 and combined["recipient"] == "A new name"
    assert combined["selected_pct"] == "25.00"
    [matching_name] = rows(filer_name="committee")
    assert matching_name["names_reported"] == 1 and matching_name["total"] == "50.00"


def test_trails_use_one_report_per_transfer_and_separate_prior_from_period_funding():
    load(
        tx(1, 100, "OR", sender="20", current=False),
        tx(2, 50, "OR", sender="20", original=1, status="Amended"),
        tx(3, 30, "OR", sender="20", day="2024-01-11"),
        tx(4, 10, "OR", sender="99"),  # No receipts from this filer in the snapshot.
        tx(5, 50, "OR", filer="20", sender="10", subtype="Cash Expenditure"),
        tx(6, 80, "OR", sender="10"),
        tx(7, 80, "CA", sender="20"),
        tx(8, 80, "OR"),
        tx(9, 80, "OR", sender="20", subtype="In-Kind Contribution"),
        tx(10, 50.29, "WA", filer="20", day="2024-01-01"),
        tx(11, 49.71, "OR", filer="20", day="2024-01-01"),
        tx(12, 300, "CA", filer="20", day="2024-01-10"),
        tx(13, 100, None, filer="20", day="2024-01-11"),
        tx(14, 500, "DC", filer="20", day="2024-02-29"),
        tx(15, 400, "CA", filer="20", day="2023-12-31"),
        tx(16, 400, "CA", filer="20", day="2024-03-01"),
        tx(17, 400, "CA", filer="20", day="2024-01-02", current=False),
    )
    form = dict(PERIOD, view="trails", filer_ids="10")
    _, transfers, summary = module.report(form, 10)
    assert (summary["receipts"], summary["senders"], summary["total"]) == (3, 2, 9000)
    assert [r["transaction_id"] for r in transfers] == ["2", "3", "4"]
    first, second, missing = transfers
    for transfer in (first, second):
        assert (transfer["upstream_outside"], transfer["upstream_total"],
                transfer["upstream_pct"]) == ("850.29", "1000.00", "85.03")
    assert (first["prior_outside"], first["prior_total"]) == ("50.29", "100.00")
    assert (second["prior_outside"], second["prior_total"]) == ("350.29", "400.00")
    assert all(missing[key] is None for key in (
        "upstream_outside", "upstream_total", "upstream_pct", "prior_outside", "prior_total",
    ))
    [same_day] = rows(view="trails", filer_ids="10", upstream_id="20",
                      start_date="2024-01-10", end_date="2024-01-10")
    assert same_day["upstream_total"] == "300.00" and same_day["prior_total"] is None
