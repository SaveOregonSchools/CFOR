"""Regression tests for receipt evidence and employer cluster triage."""

import html
import json
import re
import sqlite3

import pytest

from cfor import common
from cfor.queries import contribution_clusters as clusters
from cfor.review_store import save_finding_review, update_finding_review


PERIOD = {"start_date": "2024-01-01", "end_date": "2024-12-31"}


@pytest.fixture
def receipts(tmp_path, monkeypatch):
    path = tmp_path / "receipts.db"
    monkeypatch.setattr(common, "DB_PATH", path)
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(tmp_path / "reviews.db"))
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE transactions_all (
                TRAN_ID TEXT, FILER_ID TEXT, FILER TEXT, tran_date_iso TEXT, amount_num REAL,
                contributor_payee_name_norm TEXT, emp_name_norm TEXT, EMP_NAME TEXT,
                NOT_EMPLOYED TEXT, SELF_EMPLOYED TEXT, SUBTYPE TEXT, BOOK_TYPE TEXT,
                is_misc_transaction INTEGER, is_committee_transaction INTEGER,
                has_amount_issue INTEGER, tran_date_was_corrected INTEGER, is_default_visible INTEGER
            );
            CREATE VIEW transactions AS SELECT * FROM transactions_all WHERE is_default_visible = 1;
        """)

    def insert(*names, day="2024-01-01", amount=100, employer="A & B", filer="1", **changes):
        with sqlite3.connect(path) as conn:
            for name in names:
                txn = str(conn.execute("SELECT COUNT(*) + 1 FROM transactions_all").fetchone()[0])
                row = dict(
                    TRAN_ID=txn, FILER_ID=filer, FILER=f"Recipient {filer}", tran_date_iso=day,
                    amount_num=amount, contributor_payee_name_norm=common.normalize_name(name),
                    emp_name_norm=common.normalize_search_text(employer), EMP_NAME=employer,
                    NOT_EMPLOYED="N", SELF_EMPLOYED="N", SUBTYPE="Cash Contribution",
                    BOOK_TYPE="Individual", is_misc_transaction=0, is_committee_transaction=0,
                    has_amount_issue=0, tran_date_was_corrected=0, is_default_visible=1,
                )
                row.update(changes)
                conn.execute(f"INSERT INTO transactions_all VALUES ({','.join('?' for _ in row)})",
                             tuple(row.values()))
    return insert


def results(**changes):
    headers, rows = clusters.run({**PERIOD, **changes})
    return [dict(zip(headers, row, strict=True)) for row in rows]


def test_exact_cents_and_normalized_names_never_merge_payees_or_dates(receipts):
    receipts("Donor Alpha", "Donor J. Alpha", "Donor Beta")
    receipts("Donor Gamma", amount=100.01)
    receipts("Donor Gamma", day="2024-01-02")
    receipts("Donor Gamma", filer="2")
    receipts("Donor Gamma", employer="A & B Inc.")
    receipts("Donor Gamma", employer="Unknown")
    receipts("Donor Alpha", "Donor Beta", "Donor Gamma", employer="Self-employed")
    assert results() == []
    receipts("Donor Gamma", employer="a and b")
    row, = results()
    assert row["distinct_names"] == 3
    assert row["matching_reports"] == 4
    assert row["total_reported"] == "400.00"
    assert row["review_queue"] == "Wider activity"
    assert "repeated names" in row["ranking_reason"]
    assert not results(min_names="4") and not results(min_amount="100.01")


def test_default_record_scope_and_source_integrity(receipts):
    receipts("One", "Two")
    for change in (dict(NOT_EMPLOYED="Y"), dict(SELF_EMPLOYED="Y"), dict(SELF_EMPLOYED=""),
                   dict(BOOK_TYPE="Business Entity"), dict(SUBTYPE="In-Kind Contribution"),
                   dict(SUBTYPE="Return or Refund of Contribution"), dict(is_default_visible=0),
                   dict(is_misc_transaction=1), dict(is_committee_transaction=1),
                   dict(has_amount_issue=1), dict(tran_date_was_corrected=1)):
        receipts("Three", **change)
    assert results() == []
    receipts("Three")
    row, = results()
    assert row["transaction_ids"] == "1, 14, 2"
    assert row["total_reported"] == "300.00"
    assert not results(start_date="2024-01-02")
    assert not results(committee_id="2")


def test_separate_tiers_require_independent_support_and_preserve_ids(receipts):
    receipts("One", "Two", "Three", amount=105.23)
    receipts("Four", "Five", "Six", amount=122.45)
    receipts("Seven", "Eight", amount=150)
    row, = results()
    assert row["amounts_and_names"] == "$105.23 (3 names), $122.45 (3 names)"
    assert row["distinct_names"] == 6 and row["day_reports_all_amounts"] == 8
    assert row["day_reports_at_these_amounts"] == 6
    assert row["total_reported"] == "683.04"
    assert row["transaction_ids"] == "1, 2, 3, 4, 5, 6"
    assert row["review_queue"] == "Focused matches"
    assert results(queue="context") == []


def test_context_includes_other_employers_and_smaller_amounts(receipts):
    receipts("One", "Two", "Three")
    receipts("Four", "Five", employer="B")
    receipts("Six", employer=None)
    receipts("Seven", amount=1)
    row, = results(employer="A & B", committee_id="1")
    assert row["matching_reports"] == 3
    assert row["day_reports_all_amounts"] == 7
    assert row["day_reports_at_these_amounts"] == 6
    assert row["review_queue"] == "Wider activity"
    assert results(queue="focused") == []
    assert results(employer="Other") == []
    assert results(queue="context") == [row]


def test_repeat_names_are_counted_once_per_date_in_period(receipts):
    receipts("One", "Two", "Three")
    receipts("One", "One", "Two", amount=3, day="2024-02-01")
    receipts("One", "Two", amount=2, day="2024-03-01")
    focused, = results(end_date="2024-02-29")
    wider, = results()
    assert focused["names_on_three_or_more_dates"] == 0
    assert wider["names_on_three_or_more_dates"] == 2
    assert "frequent giving" in wider["ranking_reason"]
    assert focused["interest_score"] > wider["interest_score"]


def test_mass_giving_is_context_even_when_one_employer_dominates(receipts):
    receipts(*(f"Person {i}" for i in range(100)))
    receipts(*(f"Person {i}" for i in range(10)), amount=12, day="2024-03-01")
    big, small = results(min_amount="1")
    assert big["review_queue"] == small["review_queue"] == "Wider activity"
    assert "busy receipt day" in big["ranking_reason"]
    assert "many small contributions" in small["ranking_reason"]


def test_save_and_exclude_before_limit_without_exposing_individual_names(receipts):
    receipts("Person One", "Person Two", "Person Three", employer="<Test>")
    receipts("Other One", "Other Two", "Other Three", day="2024-02-29")
    receipts(*(f"Unrelated {n}" for n in range(17)), employer="Another", day="2024-02-29", amount=10)
    first, other = results()
    assert first["review_queue"] == "Focused matches"
    assert "busy receipt day" in other["ranking_reason"]
    assert results(max_rows="1") == [first]
    assert "<Test>" not in first["review_action"]
    assert "<script>" not in clusters.render_fields({"employer": "<script>"})
    assert "person one" not in str(first).lower()
    headers = clusters.export_headers(PERIOD)
    assert "review_action" not in headers
    assert list(clusters.export_rows(PERIOD)) == [tuple(r[k] for k in headers) for r in (first, other)]
    encoded = re.search(r'name="finding_json" value="([^"]+)"', first["review_action"])[1]
    data = json.loads(html.unescape(encoded))
    assert data["transaction_ids"] == "1, 2, 3"
    assert data["committee_ids"] == "1"
    params = dict(finding_id=first["finding_id"], investigation_name="Review",
                  review_label="explained", notes="")
    save_finding_review(**params, source_module="contribution_clusters", finding_json=json.dumps(data))
    update_finding_review(**params, excluded=True, exclusion_reason="Event")
    assert results(max_rows="1") == [other]


@pytest.mark.parametrize("bad", [
    {"start_date": "2022-12-31"}, {"end_date": "2023-12-31"}, {"start_date": "bad"},
    {"min_amount": "NaN"}, {"min_amount": "0.001"}, {"min_names": "2"}, {"max_rows": "0"},
    {"committee_id": "1 or 2"}, {"employer": "..."}, {"queue": "unsupported"},
])
def test_validation(bad):
    with pytest.raises(ValueError):
        results(**bad)
