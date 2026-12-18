"""Statewide transfer screening, denominator integrity and alternative evidence."""

import html
import json
import re
import sqlite3

import pytest

from cfor import common
from cfor.queries import investigation_patterns, rapid_transfers
from cfor.review_store import save_finding_review, update_finding_review
from test_cash_patterns import ledger, results


INTERVAL = dict(start_date="2024-01-01", end_date="2024-12-31")
BASE = [
    ("2023-11-30", 7, 6, 50),
    ("2023-12-30", 1, 2, 1000),
    ("2024-01-02", 1, 2, 1000, "receipt"),
    ("2024-01-04", 2, 3, 1000),
    ("2024-01-10", 2, 3, 1000, "receipt"),
    ("2025-02-01", 7, 6, 50),
]


def screen(**overrides):
    form = {**INTERVAL, **overrides}
    headers, rows = rapid_transfers.run(form)
    return [dict(zip(headers, r, strict=True)) for r in rows]


def test_middle_committee_dates_and_complete_denominator(ledger):
    ledger(BASE + [
        ("2023-12-26", 5, 2, 3000, "receipt"),
        ("2023-12-25", 5, 2, 8000, "receipt"),
        ("2024-01-11", 2, 6, 4000, "bill"),
        ("2024-01-12", 2, 6, 10000),
        ("2024-01-07", 6, 2, 5000, "kind"),
    ])
    # The context includes vendors and people with no committee ID.
    with sqlite3.connect(common.DB_PATH) as conn:
        conn.execute("UPDATE transactions SET CONTRIBUTOR_PAYEE_COMMITTEE_ID='' WHERE TRAN_ID IN ('7','9')")
    row, = screen(committee_id="1", end_date="2024-01-04", min_share="20")
    assert row["transaction_ids"] == "2, 3, 4, 5"
    assert row["first_date"] == "2024-01-02" and row["last_date"] == "2024-01-04"
    assert row["days_between"] == 2
    assert row["cash_contributions"] == 4000 and row["cash_expenditures"] == 5000
    assert row["receipt_share_pct"] == 25 and row["payment_share_pct"] == 20
    assert row["review_queue"] == "Concentrated activity"
    assert not screen(min_share="20.1")
    assert not screen(start_date="2024-01-03")
    assert not screen(max_days="1")
    assert not screen(queue="context")
    for focus in ("2", "3"):
        assert screen(committee_id=focus)[0]["finding_id"] == row["finding_id"]
    assert not screen(committee_id="30")


def test_exclude_same_day_reverse_service_and_missing_middle_records(ledger):
    ledger([
        ("2024-04-01", 1, 2, 10000),
        ("2024-04-03", 1, 2, 10000, "receipt"),
        ("2024-04-02", 2, 3, 10000),
        ("2024-04-03", 2, 4, 10000),
        ("2024-04-04", 2, 5, 10000, "bill"),
        ("2024-04-05", 2, 6, 10000, "receipt"),
        ("2024-04-06", 2, 1, 10000),
        ("2024-04-07", 2, 7, 4999.99),
        ("2024-04-08", 2, 8, 10000.01),
        ("2024-04-09", 2, 9, 5000),
        ("2024-04-11", 2, 10, 10000),
        ("2024-04-05", 2, 11, 10000),
    ])
    with sqlite3.connect(common.DB_PATH) as conn:
        conn.execute("UPDATE transactions SET PURPOSE_CODES='Cash Contribution; General Operational Expenses' WHERE TRAN_ID='12'")
    row, = screen(show_overlaps="1")
    assert row["payment"] == 5000 and row["days_between"] == 6
    assert row["review_queue"] == "Check reports first"  # boundary coverage
    assert not screen(min_amount="10000.01")


def test_possible_refunds_redirect_both_screens_without_netting(ledger):
    ledger(BASE + [("2024-03-31", 1, 2, 1000, "refund")])
    row, = screen(end_date="2024-01-04")
    assert row["review_queue"] == "Check reports first"
    assert row["receipt"] == 1000 and row["payment"] == 1000
    assert "3 → 7" in row["possible_reversal_ids"] and "3 → 7" in row["evidence_quality"]
    assert "7" not in row["transaction_ids"]
    original, = results(investigation_patterns, pattern_type="two_step")
    assert "3 → 7" in original["evidence_quality"]
    assert "reversal" in original["ranking_reason"]


def test_split_group_only_counted_once_and_overlaps_exposed(ledger):
    ledger([
        ("2024-01-02", 1, 2, 1000),
        ("2024-01-03", 1, 2, 1000),
        ("2024-01-04", 1, 2, 2000, "receipt"),
        ("2024-01-05", 2, 3, 2000),
        ("2024-01-06", 2, 4, 1800),
    ])
    one, = screen()
    assert one["receipt"] == 2000
    assert one["cash_contributions"] == 2000 and one["cash_expenditures"] == 3800
    assert one["similar_other_payments"] == 1
    assert one["other_candidates"] == 1 and "split" in one["evidence_quality"]
    assert len(screen(show_overlaps="1")) == 2
    payload = html.unescape(re.search(r'name="finding_json" value="([^"]+)"', one["review_action"])[1])
    assert json.loads(payload)["transaction_ids"] == one["transaction_ids"]
    params = dict(finding_id=one["finding_id"], investigation_name="Transfer review",
                  review_label="explained", notes="Checked")
    save_finding_review(**params, source_module="rapid_transfers", finding_json=payload)
    update_finding_review(**params, excluded=True, exclusion_reason="Seen")
    alternative, = screen()
    assert alternative["finding_id"] != one["finding_id"]
    assert list(rapid_transfers.export_rows(INTERVAL)) == [
        tuple(alternative[k] for k in rapid_transfers.export_headers(INTERVAL))]


def test_require_entire_split_inside_dates(ledger):
    ledger([
        ("2023-12-31", 1, 2, 1000, "receipt"),
        ("2024-01-02", 1, 2, 1000, "receipt"),
        ("2024-01-02", 1, 2, 2000),
        ("2024-01-04", 2, 3, 2000),
    ])
    assert not screen()
    row, = screen(start_date="2023-12-31", end_date="2024-01-04")
    assert row["receipt"] == 2000 and row["days_between"] == 2


def test_show_overlapping_roles_and_direct_support_without_counting_it(ledger):
    ledger(BASE + [
        ("2023-12-05", 1, 3, 4000), ("2023-12-04", 1, 3, 5000),
        ("2024-01-06", 1, 3, 6000, "bill"),
    ])
    before, = screen()
    with sqlite3.connect(common.DB_PATH) as conn:
        conn.executescript("""
            CREATE TABLE committee_statements (
              statement_id INTEGER, committee_id TEXT, effective_at TEXT,
              expiration_at TEXT, status TEXT, statement_type TEXT);
            CREATE TABLE committee_statement_people (
              statement_id INTEGER, person_name TEXT, role TEXT);
            INSERT INTO committee_statements VALUES
              (101, '2', '2023-01-01 00:00', NULL, 'Approved', 'Original'),
              (102, '3', '2023-01-01 00:00', NULL, 'Approved', 'Amendment');
            INSERT INTO committee_statement_people VALUES
              (101, 'Alex Example', 'Candidate'),
              (102, 'Alex   EXAMPLE', 'Controlling Candidate');
        """)
    after, = screen()
    detail = after["evidence_quality"]
    assert "#7 on 2023-12-05" in detail and "#8 on" not in detail and "#9 on" not in detail
    assert "Alex Example" in detail and "#101" in detail and "#102" in detail
    assert after["transaction_ids"] == "2, 3, 4, 5"
    assert after["interest_score"] == before["interest_score"]
    assert after["finding_id"] == before["finding_id"]
    with sqlite3.connect(common.DB_PATH) as conn:
        conn.execute("UPDATE committee_statements SET effective_at='2024-01-04 12:00' WHERE statement_id=101")
    assert "Alex Example" not in screen()[0]["evidence_quality"]


def test_parallel_routes_keep_distinct_intermediaries_and_all_four_reports(ledger):
    ledger(BASE + [
        ("2024-01-02", 1, 4, 2500), ("2024-01-02", 1, 4, 2500, "receipt"),
        ("2024-01-05", 4, 3, 2500), ("2024-01-06", 4, 3, 2500, "receipt"),
        # Same reports at another intermediary with reversed filing order.
        ("2024-01-02", 1, 5, 1000), ("2024-01-02", 1, 5, 1000, "receipt"),
        ("2024-01-01", 5, 3, 1000), ("2024-01-06", 5, 3, 1000, "receipt"),
        # One missing counterpart and one non-equal payment.
        ("2024-01-02", 1, 6, 3000, "receipt"), ("2024-01-03", 6, 3, 3000),
        ("2024-01-03", 6, 3, 3000, "receipt"),
        ("2024-01-02", 1, 7, 5000), ("2024-01-02", 1, 7, 5000, "receipt"),
        ("2024-01-05", 7, 3, 4000), ("2024-01-06", 7, 3, 4000, "receipt"),
    ])
    assert len(screen(parallel="1")) == 2
    one, = screen(committee_id="2", parallel="1")
    assert "2 intermediaries" in one["evidence_quality"] and "committee 4" in one["evidence_quality"]
    assert one["transaction_ids"] == "2, 3, 4, 5"
    assert not screen(parallel="1", min_amount="1000.01")
    assert not screen(parallel="1", max_days="2")
    assert not screen(parallel="1", committee_id="5")


@pytest.mark.parametrize("bad", [
    {"committee_id": "1,2"}, {"queue": "bogus"}, {"max_days": "31"}, {"max_rows": "0"},
    {"min_share": "NaN"}, {"min_amount": "0.001"}, {"start_date": "2023-12-31"},
    {"end_date": "invalid"}, {"end_date": "2023-12-30"},
])
def test_declines_invalid_input(bad):
    with pytest.raises(ValueError):
        screen(**bad)
