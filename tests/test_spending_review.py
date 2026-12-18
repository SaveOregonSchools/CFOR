"""Payee and role matches must preserve every source report and its dated role."""

from contextlib import closing
import html
import json
import re
import sqlite3

import pytest

from cfor import common, review_store
from cfor.queries import spending_review as spending


PERIOD = {"start_date": "2024-01-01", "end_date": "2024-12-31"}


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    path = tmp_path / "role.db"
    monkeypatch.setattr(common, "DB_PATH", path)
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(tmp_path / "reviews.db"))
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript("""
            CREATE TABLE committee_statements (
                committee_id TEXT, statement_id INTEGER, status TEXT, statement_type TEXT,
                effective_at TEXT, expiration_at TEXT
            );
            CREATE TABLE committee_statement_people (
                statement_id INTEGER, person_name TEXT, role TEXT
            );
            CREATE TABLE reports (
                TRAN_ID TEXT, FILER_ID TEXT, FILER TEXT, tran_date_iso TEXT,
                contributor_payee TEXT, amount_num REAL, purpose_codes TEXT,
                purp_desc TEXT, source_note TEXT, attest_by_name TEXT,
                SUBTYPE TEXT, book_type TEXT, is_committee_transaction INTEGER,
                has_amount_issue INTEGER, is_default_visible INTEGER
            );
            CREATE VIEW transactions AS SELECT * FROM reports WHERE is_default_visible = 1;
            INSERT INTO committee_statements VALUES
                ('9', 1, 'Approved', 'Original', '2024-01-01 12:00', '2024-07-01 12:00'),
                ('9', 2, 'Approved', 'Amendment', '2024-07-01 12:00', NULL),
                ('9', 3, 'Approved', 'Amendment', '2024-11-01 18:00', '2024-11-16 10:00'),
                ('9', 4, 'Filed', 'Amendment', '2024-09-01 00:00', NULL),
                ('8', 5, 'Approved', 'Original', '2024-02-02 00:00', '2024-03-03 00:00'),
                ('8', 6, 'Approved', 'Discontinuation', '2024-03-03 00:00', NULL);
            INSERT INTO committee_statement_people VALUES
                (1, 'Pat Smith', 'Treasurer'),
                (1, 'Pat Smith', 'Campaign Account Signer'),
                (1, 'Alex Lee', 'Correspondence Recipient'),
                (2, 'PAT SMITH', 'Committee Director'),
                (2, 'Pat Smith Jr', 'Treasurer'),
                (2, 'D Li', 'Chief Petitioner'),
                (3, 'Kane Daley', 'Treasurer'),
                (4, 'Alex Lee', 'Treasurer'),
                (5, 'Alex Lee', 'Candidate'),
                (6, 'Alex Lee', 'Candidate');
        """)

        def add(tid, day, *, payee="Pat Smith", amount=500, purpose="", description="",
                note="", attester="", subtype="Cash Expenditure", book="Individual",
                committee="9", committee_flag=0, issue=0, visible=1):
            conn.execute("INSERT INTO reports VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                str(tid), committee, "Committee " + committee, "2024-" + day,
                payee, amount, purpose, description, note, attester, subtype,
                book, committee_flag, issue, visible,
            ))
            conn.commit()
        yield add


def results(**changes):
    headers, rows = spending.run(dict(PERIOD, **changes))
    return [dict(zip(headers, row, strict=True)) for row in rows]


def test_dated_roles_and_denominator(ledger):
    ledger(13, "08-10", amount=499.99, attester="Pat Smith")
    ledger(12, "02-04", payee="PAT  Smith ", amount=0.01)
    ledger(11, "02-04", description="Consulting")
    # Other payees and reimbursements stay in gross cash spent.
    ledger(14, "01-01", payee="Some vendor", book="Business")
    ledger(15, "02-05", purpose="Reimbursement for Personal Expenditures")
    ledger(16, "02-06", visible=0)
    ledger(17, "02-06", issue=1)
    ledger(18, "02-06", subtype="Loan Payment (Non-Exempt)")
    ledger(19, "02-06", amount=-10)
    row, = results(min_share="50")
    assert row["cash_total"] == "1,000.00"
    assert row["committee_cash_spending"] == "2,000.00"
    assert row["share_percent"] == "50.00"
    assert row["roles"] == "Campaign Account Signer, Committee Director, Treasurer"
    assert row["statement_ids"] == "1, 2"
    assert "2024-07-01 12:00" in row["statement_history"]
    assert row["transaction_ids"] == "11, 12, 13"
    assert row["attester_name_matches"] == 1
    assert row["transaction_count"] == 3 and row["payment_days"] == 2
    assert "#11 on 2024-02-04 $500.00 under statement #1" in row["payment_details"]
    assert "Consulting" in row["payment_details"]
    assert "$499.99 under statement #2" in row["payment_details"]
    assert "Verify identity" in row["evidence_quality"]
    assert not results(min_amount="1000.01")
    assert not results(min_share="50.01")
    assert not results(min_days="3")
    assert not results(committee_id="8")
    assert not results(end_date="2024-02-29", min_amount="1")


def test_ambiguous_or_absent_roles_do_not_match(ledger):
    for i, day in enumerate(("01-01", "07-01", "11-01", "11-08", "11-16")):
        ledger(i, day)
    ledger(10, "02-02", payee="Pat Smith Jr")  # Later appointment only.
    ledger(11, "02-02", payee="Pat A Smith")
    ledger(12, "02-02", payee="Alex Lee")  # Correspondence only.
    ledger(13, "09-05", payee="Alex Lee")  # Unapproved statement.
    ledger(14, "09-04", payee="D Li")
    ledger(15, "09-05", book="Business")
    ledger(16, "09-05", committee_flag=1)
    ledger(17, "03-04", committee="8", payee="Alex Lee")  # Discontinued.
    assert not results(min_days="1", min_amount="1")
    ledger(18, "02-02", committee="8", payee="Alex Lee")
    ledger(19, "03-02", committee="8", payee="Alex Lee")
    assert results()[0]["transaction_ids"] == "18, 19"


def test_reimbursement_wording_and_underlying_purchases(ledger):
    ledger(1, "03-01", purpose="Management Services; Reimbursement for Personal Expenditures")
    ledger(2, "03-02", description="Expenses REIMBURSED")
    ledger(3, "03-03", note="refund of registration")
    ledger(4, "03-04", subtype="Personal Expenditure for Reimbursement")
    ledger(5, "04-01")
    ledger(6, "04-02")
    regular, = results()
    reimb, = results(payment_type="reimbursement")
    assert regular["transaction_ids"] == "5, 6"
    assert reimb["transaction_ids"] == "1, 2, 3"
    assert reimb["committee_cash_spending"] == "2,500.00"
    assert "underlying purchases" in reimb["next_check"]
    assert len(results(payment_type="all")) == 2


def test_routine_fees_receive_less_weight_and_save_keeps_statement_evidence(ledger):
    ledger(1, "02-02", description="C&E Reporting")
    ledger(2, "03-02", description="Treasurer services")
    ledger(3, "02-02", committee="8", payee="Alex Lee", description="<Test>")
    ledger(4, "03-02", committee="8", payee="Alex Lee")
    first, second = results()
    assert first["interest_score"] > second["interest_score"]
    assert second["review_queue"] == "Filing services wording"
    assert "75%" in second["ranking_reason"]
    assert "<Test>" not in first["review_action"]
    assert spending.export_headers(PERIOD) == spending.HEADERS[:-1]
    assert list(spending.export_rows(PERIOD))[0] == tuple(first[k] for k in spending.HEADERS[:-1])
    payload = html.unescape(re.search(r'name="finding_json" value="([^"]+)"', first["review_action"])[1])
    assert json.loads(payload)["statement_ids"] == "5"
    assert json.loads(payload)["transaction_ids"] == "3, 4"
    review_store.save_finding_review(
        finding_id=first["finding_id"], source_module=spending.META["key"], finding_json=payload,
        investigation_name="Testing", review_label="interesting", notes="Verify records",
    )
    review_store.update_finding_review(
        first["finding_id"], investigation_name="Testing", review_label="explained", notes="",
        excluded=True, exclusion_reason="Records checked",
    )
    assert results(max_rows="1") == [second]


def test_mixed_roles_or_purposes_remain_in_main_queue(ledger):
    ledger(1, "03-02", description="Treasurer services")
    ledger(2, "04-03", description="Bookkeeping")
    assert results()[0]["review_queue"] == "Filing services wording"
    ledger(3, "08-02", description="Bookkeeping")  # Now listed as director only.
    assert results()[0]["review_queue"] == "Payee name match"
    ledger(4, "05-04", description="Other services")
    assert results(end_date="2024-05-04")[0]["review_queue"] == "Payee name match"


def test_multiple_names_and_filers_do_not_merge(ledger):
    ledger(1, "08-02", payee="Pat Smith")
    ledger(2, "08-03", payee="Pat Smith Jr")
    ledger(3, "02-03", payee="Alex Lee", committee="8")
    assert not results(min_amount="1")
    rows = results(min_days="1", min_amount="500")
    assert {(r["payee"], r["share_percent"]) for r in rows} == {
        ("Pat Smith", "50.00"), ("Pat Smith Jr", "50.00"), ("Alex Lee", "100.00")
    }


@pytest.mark.parametrize("changes", [
    {"start_date": ""}, {"end_date": "2023-12-31"}, {"end_date": "2025-01-01"},
    {"committee_id": "9,8"}, {"committee_id": "8", "end_date": "2030-01-01"},
    {"min_amount": "NaN"}, {"min_amount": "-1"}, {"min_amount": "0.001"},
    {"min_share": "100.01"}, {"min_days": "0"}, {"payment_type": "bad"},
])
def test_invalid_options_fail_before_query(changes):
    with pytest.raises(ValueError):
        results(**changes)


def test_fields_and_missing_statement_data(tmp_path, monkeypatch):
    raw = spending.render_fields({"committee_id": '"><script>', "payment_type": "all"})
    assert "<script>" not in raw and 'value="all" selected' in raw
    path = tmp_path / "empty.db"
    path.touch()
    monkeypatch.setattr(common, "DB_PATH", path)
    with pytest.raises(ValueError, match="Statement of Organization"):
        results()
