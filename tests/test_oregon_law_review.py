import sqlite3

import pytest

import cfor.common
from cfor.queries import oregon_law_review


COLUMNS = [
    "source_line_number", "TRAN_ID", "ORIGINAL_ID", "TRAN_STATUS",
    "tran_date_iso", "filed_date_iso", "due_date_iso", "FILER_ID", "FILER",
    "CONTRIBUTOR_PAYEE", "CONTRIBUTOR_PAYEE_COMMITTEE_ID", "SUBTYPE",
    "amount_num", "aggregate_amount_num", "transaction_direction", "BOOK_TYPE",
    "ADDR_LINE1", "CITY", "COUNTY", "STATE", "OCCPTN_TXT", "EMP_NAME",
    "EMP_CITY", "EMP_STATE", "NOT_EMPLOYED", "SELF_EMPLOYED",
    "PURPOSE_CODES", "PURP_DESC", "INTRST_RATE", "PYMT_SCHED_TXT",
]


def _insert(conn: sqlite3.Connection, line: int, transaction_id: str, **values) -> None:
    defaults = {
        "source_line_number": line,
        "TRAN_ID": transaction_id,
        "ORIGINAL_ID": transaction_id,
        "TRAN_STATUS": "Original",
        "tran_date_iso": "2025-06-01",
        "filed_date_iso": "2025-06-02 12:00:00",
        "due_date_iso": "2025-07-01 23:59:59",
        "FILER_ID": "9",
        "FILER": "Test Committee",
        "CONTRIBUTOR_PAYEE": "Complete Counterparty",
        "CONTRIBUTOR_PAYEE_COMMITTEE_ID": "",
        "SUBTYPE": "Cash Contribution",
        "amount_num": 50.0,
        "aggregate_amount_num": 50.0,
        "transaction_direction": "money_in",
        "BOOK_TYPE": "Business Entity",
        "ADDR_LINE1": "1 Main St",
        "CITY": "Salem",
        "COUNTY": "Marion",
        "STATE": "OR",
        "OCCPTN_TXT": "",
        "EMP_NAME": "",
        "EMP_CITY": "",
        "EMP_STATE": "",
        "NOT_EMPLOYED": "",
        "SELF_EMPLOYED": "",
        "PURPOSE_CODES": "",
        "PURP_DESC": "",
        "INTRST_RATE": "",
        "PYMT_SCHED_TXT": "",
    }
    defaults.update(values)
    placeholders = ", ".join("?" for _ in COLUMNS)
    conn.execute(
        f"INSERT INTO transactions ({', '.join(COLUMNS)}) VALUES ({placeholders})",
        [defaults[column] for column in COLUMNS],
    )


@pytest.fixture()
def law_review_db(tmp_path, monkeypatch):
    db_path = tmp_path / "law-review.db"
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE transactions (
                source_line_number INTEGER, TRAN_ID TEXT, ORIGINAL_ID TEXT,
                TRAN_STATUS TEXT, tran_date_iso TEXT, filed_date_iso TEXT,
                due_date_iso TEXT, FILER_ID TEXT, FILER TEXT,
                CONTRIBUTOR_PAYEE TEXT, CONTRIBUTOR_PAYEE_COMMITTEE_ID TEXT,
                SUBTYPE TEXT, amount_num REAL, aggregate_amount_num REAL,
                transaction_direction TEXT, BOOK_TYPE TEXT, ADDR_LINE1 TEXT,
                CITY TEXT, COUNTY TEXT, STATE TEXT, OCCPTN_TXT TEXT,
                EMP_NAME TEXT, EMP_CITY TEXT, EMP_STATE TEXT, NOT_EMPLOYED TEXT,
                SELF_EMPLOYED TEXT, PURPOSE_CODES TEXT, PURP_DESC TEXT,
                INTRST_RATE TEXT, PYMT_SCHED_TXT TEXT
            );
            CREATE TABLE committee_money_edges (
                transaction_id TEXT, source_committee_id TEXT,
                target_committee_id TEXT, transaction_date TEXT,
                amount REAL, reporter_role TEXT
            );
            """
        )

        _insert(
            conn, 1, "100", filed_date_iso="2025-06-10 12:00:00",
            due_date_iso="2025-06-03 23:59:59",
        )
        _insert(
            conn, 2, "101", TRAN_STATUS="Amended",
            filed_date_iso="2025-06-10 12:00:00",
            due_date_iso="2025-06-03 23:59:59",
        )
        _insert(
            conn, 3, "200", CONTRIBUTOR_PAYEE="Person With No Address",
            aggregate_amount_num=150, BOOK_TYPE="Individual", ADDR_LINE1="",
            OCCPTN_TXT="Teacher", EMP_NAME="District", EMP_CITY="Salem",
            EMP_STATE="OR",
        )
        _insert(
            conn, 4, "201", CONTRIBUTOR_PAYEE="Person Missing Employment",
            aggregate_amount_num=175, BOOK_TYPE="Individual", OCCPTN_TXT="",
            EMP_NAME="", EMP_CITY="", EMP_STATE="",
        )
        _insert(
            conn, 5, "202", CONTRIBUTOR_PAYEE="Person Not Employed",
            aggregate_amount_num=200, BOOK_TYPE="Individual", NOT_EMPLOYED="Y",
        )
        _insert(
            conn, 6, "203", CONTRIBUTOR_PAYEE="Self Employed Person",
            aggregate_amount_num=225, BOOK_TYPE="Individual", OCCPTN_TXT="Writer",
            SELF_EMPLOYED="Y",
        )
        _insert(
            conn, 12, "204",
            CONTRIBUTOR_PAYEE="Miscellaneous Cash Contributions $100 and under",
            aggregate_amount_num=800, ADDR_LINE1="", CITY="", STATE="",
        )
        _insert(
            conn, 7, "300", CONTRIBUTOR_PAYEE="Incomplete Payee",
            SUBTYPE="Cash Expenditure", amount_num=500, aggregate_amount_num=500,
            transaction_direction="money_out", CITY="", COUNTY="", STATE="",
        )
        _insert(
            conn, 8, "400", CONTRIBUTOR_PAYEE="Complete Payee",
            SUBTYPE="Cash Expenditure", amount_num=750, aggregate_amount_num=750,
            transaction_direction="money_out",
            PURPOSE_CODES="General Operational Expenses (need description)",
        )
        _insert(
            conn, 9, "500", CONTRIBUTOR_PAYEE="Loan Source",
            SUBTYPE="Loan Received (Non-Exempt)", amount_num=1000,
            aggregate_amount_num=1000, INTRST_RATE="", PYMT_SCHED_TXT="",
        )
        _insert(
            conn, 10, "600", CONTRIBUTOR_PAYEE="Committee Two",
            CONTRIBUTOR_PAYEE_COMMITTEE_ID="2", SUBTYPE="In-Kind Contribution",
            amount_num=300, aggregate_amount_num=300,
        )
        _insert(
            conn, 11, "601", CONTRIBUTOR_PAYEE="Committee Three",
            CONTRIBUTOR_PAYEE_COMMITTEE_ID="3", SUBTYPE="In-Kind Contribution",
            amount_num=400, aggregate_amount_num=400,
        )
        conn.executemany(
            "INSERT INTO committee_money_edges VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("600", "2", "9", "2025-06-01", 300, "recipient"),
                ("699", "2", "9", "2025-06-01", 300, "source"),
                ("601", "3", "9", "2025-06-01", 400, "recipient"),
            ],
        )

    monkeypatch.setattr(cfor.common, "DB_PATH", db_path)
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(tmp_path / "reviews.db"))
    return db_path


def _form(rule_id: str) -> dict:
    return {
        "filer_ids": "9",
        "rule_id": rule_id,
        "start_date": "2025-01-01",
        "end_date": "2026-01-28",
        "min_late_hours": "0.1",
        "max_rows": "50",
    }


def test_transaction_level_law_checks_are_explainable(law_review_db) -> None:
    late = oregon_law_review._query(_form("or_recorded_filing_after_due"))
    assert {row[9]: row[1] for row in late} == {
        "100": "potential_issue", "101": "additional_facts_needed"
    }

    contributors = oregon_law_review._query(
        _form("or_contributor_detail_over_100")
    )
    assert {row[9] for row in contributors} == {"200", "201"}
    employment = next(row for row in contributors if row[9] == "201")
    assert employment[1] == "additional_facts_needed"
    assert "employer name" in employment[16]

    payees = oregon_law_review._query(_form("or_payee_detail_over_100"))
    assert [row[9] for row in payees] == ["300"]
    assert "city or county" in payees[0][16]

    descriptions = oregon_law_review._query(
        _form("or_required_description_missing")
    )
    assert {row[9] for row in descriptions} == {"400", "600", "601"}

    loans = oregon_law_review._query(_form("or_loan_terms_missing"))
    assert [row[9] for row in loans] == ["500"]
    assert "interest rate" in loans[0][16]
    assert "repayment schedule" in loans[0][16]


def test_citations_exports_and_conservative_in_kind_states(law_review_db) -> None:
    rows = oregon_law_review._query(_form("or_in_kind_cross_report"))
    assert {row[9]: row[1] for row in rows} == {
        "600": "appears_consistent", "601": "cannot_evaluate"
    }
    assert all('href="https://' in row[18] for row in rows)
    assert all('<button type="submit">Save</button>' in row[21] for row in rows)

    exported = list(oregon_law_review.export_rows(_form("or_loan_terms_missing")))
    assert len(exported) == 1
    assert "ORS 260.056" in exported[0][18]
    assert "<a" not in exported[0][18]

    all_rows = oregon_law_review._query(_form("all"))
    assert all(row[3] != "or_in_kind_cross_report" for row in all_rows)
    assert {row[3] for row in all_rows} == {
        "or_recorded_filing_after_due",
        "or_contributor_detail_over_100",
        "or_payee_detail_over_100",
        "or_required_description_missing",
        "or_loan_terms_missing",
    }


def test_ruleset_rejects_dates_outside_its_supported_period(law_review_db) -> None:
    with pytest.raises(ValueError, match="do not overlap"):
        oregon_law_review._query(
            {**_form("all"), "start_date": "2026-02-01", "end_date": "2026-03-01"}
        )


def test_missing_aggregate_and_unverified_amendments_are_context_only(law_review_db):
    with sqlite3.connect(law_review_db) as conn:
        _insert(conn, 17, "701", aggregate_amount_num=None, amount_num=999,
                ADDR_LINE1="", SUBTYPE="Items Sold at Fair Market Value")
        _insert(conn, 18, "702", aggregate_amount_num=None, amount_num=777,
                transaction_direction="money_out", CITY="", STATE="",
                SUBTYPE="Miscellaneous Other Disbursement", PURP_DESC="Description")
        _insert(conn, 19, "703", ORIGINAL_ID="202", TRAN_STATUS="Amended",
                filed_date_iso="2025-12-01")
    all_results = oregon_law_review._query(_form("all"))
    assert not ({"101", "701", "702", "703"} & {r[9] for r in all_results})
    for rule_id, tid in [("or_contributor_detail_over_100", "701"),
                         ("or_payee_detail_over_100", "702")]:
        rows = oregon_law_review._query(_form(rule_id))
        detail = next(row for row in rows if row[9] == tid)
        assert detail[1] == "additional_facts_needed"
        assert detail[13] == ""
        assert "annual aggregate is missing" in detail[17]
        assert "records calendar-year aggregate" not in detail[17]
    timing = oregon_law_review._query(_form("or_recorded_filing_after_due"))
    assert {row[9] for row in timing} == {"100", "101"}


def test_in_kind_cash_coincidence_and_competing_candidates(law_review_db):
    with sqlite3.connect(law_review_db) as conn:
        conn.execute("ALTER TABLE committee_money_edges ADD subtype TEXT")
        conn.execute("UPDATE committee_money_edges SET subtype='Cash Expenditure' WHERE transaction_id='699'")
        conn.executemany(
            "INSERT INTO committee_money_edges VALUES (?, '3','9','2025-06-01',400,'source','In-Kind')",
            [("701",), ("702",)],
        )
    rows = oregon_law_review._query(_form("or_in_kind_cross_report"))
    assert {r[1] for r in rows} == {"cannot_evaluate"}
    assert "Cash Expenditure" in next(r[17] for r in rows if r[9] == "600")
    assert "no unique pairing" in next(r[17] for r in rows if r[9] == "601")
