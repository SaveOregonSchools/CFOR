"""Regression checks for evidence, ranking and matched-period comparisons."""

import html
import json
import re
import sqlite3

import pytest

from cfor import common
from cfor.investigation_schema import create_investigation_tables
from cfor.queries import (
    committee_activity_patterns as activity,
    coordination_patterns as coordination,
    investigation_patterns as paths,
)
from cfor.review_store import save_finding_review, stable_finding_id, update_finding_review


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    db = tmp_path / "cash.db"
    monkeypatch.setattr(common, "DB_PATH", db)
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(tmp_path / "reviews.db"))

    def build(rows, names=(), *, omit_filers=False):
        with sqlite3.connect(db) as conn:
            conn.executescript("""
                CREATE TABLE transactions (
                    source_line_number INTEGER, TRAN_ID TEXT, ORIGINAL_ID TEXT,
                    TRAN_STATUS TEXT, tran_date_iso TEXT, FILER_ID TEXT, FILER TEXT,
                    CONTRIBUTOR_PAYEE TEXT, CONTRIBUTOR_PAYEE_COMMITTEE_ID TEXT,
                    amount_num REAL, SUBTYPE TEXT, transaction_direction TEXT,
                    filed_date_iso TEXT, ATTEST_BY_NAME TEXT, FILED_BY_NAME TEXT,
                    PURPOSE_CODES TEXT
                );
                CREATE TABLE filers(filer_id TEXT PRIMARY KEY, filer TEXT);
            """)
            conn.executemany("INSERT INTO filers VALUES (?, ?)",
                             [(str(i), f"Committee {i}") for i in range(1, 31)])
            for line, (day, source, target, amount, *extras) in enumerate(rows, 1):
                kind = extras[0] if extras else "send"
                received = kind in {"receipt", "kind", "refund"}
                subtype = {"receipt": "Cash Contribution", "kind": "In-Kind Contribution",
                           "refund": "Return or Refund of Contribution"}.get(kind, "Cash Expenditure")
                filer, other = (target, source) if received else (source, target)
                conn.execute("""
                    INSERT INTO transactions VALUES (
                        ?, ?, ?, 'Original', ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?
                    )
                """, (line, str(line), str(line), day, filer, f"Committee {filer}",
                      f"Committee {other}", other, amount, subtype,
                      "money_in" if received else "money_out", day,
                      "General Operational Expenses" if kind == "bill" else "Cash Contribution"))
            create_investigation_tables(conn)
            if omit_filers:
                conn.execute("DROP TABLE filers")
            for committee, first, last in names:
                conn.execute("""
                    INSERT INTO committee_filing_people (
                        committee_id, person_name, person_name_norm, relationship_type,
                        source_type, first_transaction_date, last_transaction_date, filing_record_count
                    ) VALUES (?, 'Shared Name', 'shared name', 'attester', 'transaction', ?, ?, 1)
                """, (committee, first, last))
    return build


def results(module, **form):
    form.setdefault("committee_id", "1")
    headers, rows = module.run(form)
    return [dict(zip(headers, row, strict=True)) for row in rows]


def test_split_receipt_is_one_candidate_with_every_report(ledger):
    ledger([
        ("2024-01-01", 1, 2, 1000),
        ("2024-01-01", 1, 2, 1000),
        ("2024-01-01", 1, 2, 2000, "receipt"),
        ("2024-01-02", 2, 3, 2000),
        ("2024-01-05", 2, 3, 2000, "receipt"),
        ("2024-01-06", 2, 1, 2000, "kind"),
        ("2024-01-07", 2, 1, 2000, "refund"),
    ])
    row, = results(paths, end_date="2024-01-02")
    assert row["pattern_type"] == "Two-step path"
    assert row["amount_1"] == row["amount_2"] == "2,000.00"
    assert row["transaction_ids"] == "1, 2, 3, 4, 5"
    assert row["corroborated_edges"] == 0
    assert row["review_queue"] == "Possible reporting explanations"
    assert "possible split" in row["evidence_quality"]
    assert "date differences" in row["evidence_quality"]
    assert results(paths, queue="leads") == []
    assert results(paths, pattern_type="return_flow") == []
    assert len(results(paths, queue="explanations")) == 1


def test_same_day_path_has_no_implied_order_or_support_for_bills(ledger):
    # Insert the second leg first. A row number is not a time of day.
    ledger([("2024-01-01", 2, 3, 1000, "bill"), ("2024-01-01", 1, 2, 1000)])
    row, = results(paths, max_days="0")
    assert row["review_queue"] == "Insufficient information"
    assert row["interest_score"] < 40
    assert "order is uncertain" in row["explanation"]
    assert "other purposes" in row["evidence_quality"]
    assert not results(paths, pattern_type="recurring")


def test_recurrence_requires_non_overlapping_dates_and_uncommon_amounts(ledger):
    rows = []
    for month, amount in (("01", 1327.31), ("03", 1625.75), ("05", 1000), ("07", 1000)):
        rows.extend([
            (f"2024-{month}-01", 1, 2, amount),
            (f"2024-{month}-01", 1, 2, amount, "receipt"),
            (f"2024-{month}-02", 2, 3, amount),
            (f"2024-{month}-02", 2, 3, amount, "receipt"),
        ])
    ledger(rows)
    row, = results(paths, pattern_type="recurring")
    assert row["transaction_ids"] == "1, 2, 3, 4, 5, 6, 7, 8"
    assert row["last_date"] == "2024-03-02"
    assert row["corroborated_edges"] == 4
    assert row["review_queue"] == "Money-flow leads"
    grouped = results(paths, max_days="7")
    assert len(grouped) == 3
    assert grouped[0]["pattern_type"] == "Recurring two-step path"
    assert grouped[0]["other_candidates"] == 2
    assert "<details>" in grouped[0]["review_action"]
    assert len(results(paths, max_days="7", show_overlaps="1")) == 5


def test_ambiguous_reports_remain_separate_and_a_dismissal_backfills(ledger):
    ledger([
        ("2024-01-01", 1, 2, 1000), ("2024-01-01", 1, 2, 1000),
        ("2024-01-01", 1, 2, 1000, "receipt"), ("2024-01-02", 2, 3, 1000),
    ])
    rows = results(paths, show_overlaps="1")
    assert [r["transaction_ids"] for r in rows] == ["1, 4", "2, 4", "3, 4"]
    assert all("ambiguous" in r["evidence_quality"] for r in rows)
    first, = results(paths, max_rows="1")
    assert first["other_candidates"] == 2
    encoded = re.search(r'name="finding_json" value="([^"]+)"', first["review_action"])[1]
    payload = json.loads(html.unescape(encoded))
    params = dict(finding_id=first["finding_id"], investigation_name="Test",
                  review_label="false_positive", notes="")
    save_finding_review(**params, source_module="investigation_patterns",
                        finding_json=json.dumps(payload))
    update_finding_review(**params, excluded=True, exclusion_reason="Dismissed")
    second, = results(paths, max_rows="1")
    assert second["transaction_ids"] == "2, 4"
    assert second["other_candidates"] == 1


def test_frequent_shared_name_does_not_increase_score_and_periods_must_overlap(ledger):
    ledger([
        ("2024-01-01", 1, 2, 1327), ("2024-01-02", 2, 3, 1327),
        ("2024-05-01", 1, 2, 1327), ("2024-05-02", 2, 3, 1327),
    ], [(i, "2024-01-01", "2024-01-02") for i in range(1, 21)] + [
        (1, "2024-05-01", "2024-05-01"), (2, "2024-05-02", "2024-05-02"),
    ])
    a, b = results(paths, max_days="7", pattern_type="two_step")
    assert a["shared_filing_person"] == "Shared Name"
    assert b["shared_filing_person"] == ""
    assert a["interest_score"] == b["interest_score"]
    assert "no weight" in a["ranking_reason"]
    assert "attester" in a["ranking_reason"]
    assert "Verify identity" in a["ranking_reason"]


def test_previous_date_offset_path_exclusion_survives_reconciliation(ledger):
    ledger([
        ("2024-01-01", 1, 2, 1100), ("2024-01-03", 1, 2, 1100, "receipt"),
        ("2024-01-04", 2, 3, 1100), ("2024-01-04", 2, 3, 1100, "receipt"),
    ])
    row, = results(paths)
    assert row["transaction_ids"] == "1, 2, 3, 4"
    # The old view used report 2 as the first leg and both same-day reports on leg 2.
    before = dict(pattern_type="Two-step path", first_date="2024-01-03",
                  last_date="2024-01-04", committee_ids="1, 2, 3", transaction_ids="2, 3, 4")
    params = dict(finding_id=stable_finding_id("investigation_patterns", before),
                  investigation_name="Previous", review_label="false_positive", notes="")
    save_finding_review(**params, source_module="investigation_patterns",
                        finding_json=json.dumps(before))
    update_finding_review(**params, excluded=True, exclusion_reason="Already reviewed")
    assert results(paths) == []


def test_legacy_activity_and_coordination_work_without_a_filer_directory(ledger):
    ledger([
        ("2024-01-01", 1, 2, 1000), ("2024-01-01", 1, 3, 1000),
        ("2024-01-01", 1, 4, 1000), ("2024-01-01", 5, 2, 1000),
        ("2024-01-01", 6, 2, 1000),
    ], omit_filers=True)
    row, = results(activity, pattern_type="repeated_amount")
    assert row["focus_committee"] == "Committee 1 (1)"
    row, = results(coordination, pattern_type="synchronized_equal")
    assert "Committee 6 (6)" in row["other_committees"]


def test_activity_collapses_equal_windows_and_counts_combined_reports_once(ledger):
    ledger([
        ("2024-01-01", 1, 2, 1000), ("2024-01-01", 1, 2, 1000),
        ("2024-01-01", 1, 2, 2000, "receipt"), ("2024-01-02", 1, 3, 2000),
        ("2024-01-03", 1, 4, 2000), ("2024-01-04", 1, 5, 2000, "kind"),
    ])
    row, = results(activity, start_date="2024-01-01", end_date="2024-01-04")
    assert row["transaction_count"] == 3
    assert row["total_amount"] == "6,000.00"
    assert row["transaction_ids"] == "1, 2, 3, 4, 5"
    assert row["other_candidates"] == 1
    assert len(results(activity, show_overlaps="1")) == 2


def test_annual_compares_same_cutoff_and_reports_missing_years_and_all_ids(ledger):
    ledger([
        ("2020-01-01", 1, 2, 1000), ("2024-01-01", 1, 2, 1000),
        ("2024-11-01", 1, 2, 1000000),
        *[("2026-07-01", 1, 2, 1000) for _ in range(105)],
        ("2026-08-24", 6, 7, 1000),
    ])
    row, = results(activity, pattern_type="annual_shift", start_date="2026-01-01")
    assert row["change_ratio"] == "105.00"
    assert "01-01 through 08-24" in row["comparison_period"]
    assert "2020, 2024" in row["comparison_period"]
    assert "No qualifying rows in 2022" in row["comparison_period"]
    assert len(row["transaction_ids"].split(", ")) == 105
    assert "$" not in row["change_ratio"]
    assert not results(activity, pattern_type="annual_shift", start_date="2026-07-01")


def test_pass_through_shared_outgoing_payments_form_one_group(ledger):
    ledger([
        ("2024-01-01", 1, 2, 3000), ("2024-01-01", 5, 2, 3000),
        ("2024-01-01", 2, 3, 1200), ("2024-01-02", 2, 4, 1800),
        ("2024-01-02", 2, 4, 1800, "receipt"),
    ])
    form = dict(committee_id="2", pattern_type="pass_through", min_participants="2")
    row, = results(coordination, **form)
    assert row["other_candidates"] == 1
    assert row["transaction_count"] == 3
    assert "order is uncertain" in row["explanation"]
    assert "1 other incoming" in row["ranking_reason"]
    assert row["transaction_ids"] == "1, 3, 4, 5"
    assert len(results(coordination, **form, show_overlaps="1")) == 2
    # A focus that is the last recipient must still find the entire window.
    assert len(results(coordination, **dict(form, committee_id="4"))) == 1


def test_coordination_counts_repeat_senders_and_exports_plain_evidence(ledger):
    ledger([
        ("2024-01-01", 1, 2, 1000), ("2024-01-01", 1, 2, 1000),
        ("2024-01-03", 5, 2, 1000), ("2024-01-03", 6, 2, 1000),
    ])
    form = dict(committee_id="6", start_date="2024-01-01", end_date="2024-01-05")
    row, = results(coordination, **form)
    assert row["participant_count"] == 4
    assert "4 payments" in row["explanation"]
    assert "3 committees" in row["explanation"]
    export, = coordination.export_rows(form)
    assert len(export) == len(coordination.export_headers(form))
    assert export[-1] == row["finding_id"]
    assert "<details>" not in str(export)
