import sqlite3

import cfor.common
from cfor.queries import reporting_review


def _database(path):
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """
            CREATE TABLE transactions (
                source_line_number INTEGER, TRAN_ID TEXT, ORIGINAL_ID TEXT,
                TRAN_STATUS TEXT, tran_date_iso TEXT, filed_date_iso TEXT,
                due_date_iso TEXT, FILER_ID TEXT, FILER TEXT, SUBTYPE TEXT,
                amount_num REAL, contributor_payee_norm TEXT,
                CONTRIBUTOR_PAYEE TEXT
            );
            CREATE TABLE campaign_finance_penalties (
                case_number TEXT, filer_name TEXT, filer_id TEXT, violation TEXT,
                penalty_amount REAL, status TEXT, final_order_date TEXT,
                violation_month TEXT, violation_year INTEGER
            );
            """
        )
        rows = [
            (1, "100", "100", "Original", "2026-01-01", "2026-03-01", "2026-01-15", "9", "Test Committee", "Cash Contribution", 500, "donor one", "Donor One"),
            (2, "101", "101", "Original", "2026-01-02", "2026-03-01", "2026-01-15", "9", "Test Committee", "Cash Contribution", 600, "donor two", "Donor Two"),
            (3, "200", "200", "Original", "2026-02-01", "2026-02-02", "2026-02-05", "9", "Test Committee", "Cash Contribution", 100, "donor old", "Donor Old"),
            (4, "201", "200", "Amended", "2026-02-01", "2026-02-10", "2026-02-05", "9", "Test Committee", "Cash Contribution", 1500, "donor new", "Donor New"),
        ]
        conn.executemany("INSERT INTO transactions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        conn.execute(
            "INSERT INTO campaign_finance_penalties VALUES "
            "('CASE-1', 'Test Committee', '9', 'Late filing', 250, "
            "'Referred to Collections', '2026-04-01', 'January', 2026)"
        )


def test_versioned_reporting_observations(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "reporting.db"
    _database(db_path)
    monkeypatch.setattr(cfor.common, "DB_PATH", db_path)
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(tmp_path / "reviews.db"))
    common = {
        "filer_ids": "9", "min_delay_days": "7", "min_cluster_count": "2",
        "min_amount_change": "100", "max_rows": "20",
    }

    late = reporting_review._query(
        {**common, "rule_id": "recorded_filing_after_due_date"}
    )
    assert {row[8] for row in late} >= {"100", "101"}
    assert all(row[0] == "2026.12-v2" for row in late)

    cluster = reporting_review._query(
        {**common, "rule_id": "bulk_late_filing_cluster"}
    )
    assert len(cluster) == 1
    assert "2 transactions" in cluster[0][14]

    amendments = reporting_review._query(
        {**common, "rule_id": "material_transaction_version_change"}
    )
    assert len(amendments) == 1
    assert amendments[0][9] == "200"
    assert "amount $100.00 to $1,500.00" in amendments[0][14]

    penalties = reporting_review._query(
        {**common, "rule_id": "penalty_status_needs_attention"}
    )
    assert len(penalties) == 1
    assert penalties[0][4] == "high_attention"
    assert penalties[0][10] == "CASE-1"


def test_current_view_uses_complete_same_filer_originals(tmp_path, monkeypatch):
    path = tmp_path / "versions.db"
    _database(path)
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            ALTER TABLE transactions RENAME TO transactions_all;
            ALTER TABLE transactions_all ADD is_complete INTEGER DEFAULT 1;
            ALTER TABLE transactions_all ADD is_deleted INTEGER DEFAULT 0;
            ALTER TABLE transactions_all ADD is_default_visible INTEGER DEFAULT 1;
            UPDATE transactions_all SET is_default_visible=0, tran_date_iso='2025-12-01'
            WHERE TRAN_ID='200';
            UPDATE transactions_all SET filed_date_iso='2026-08-01' WHERE TRAN_ID='201';
            CREATE VIEW transactions AS
                SELECT * FROM transactions_all WHERE is_default_visible=1;
        """)
    monkeypatch.setattr(cfor.common, "DB_PATH", path)
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(tmp_path / "reviews.db"))
    form = {"filer_ids": "9", "start_date": "2026-02-01", "end_date": "2026-02-28",
            "min_delay_days": "7"}
    rows = reporting_review._query(form)
    assert [row[1] for row in rows] == ["material_transaction_version_change"]
    assert rows[0][8] == "200, 201"
    assert "amount $100.00 to $1,500.00" in rows[0][14]
    assert "2025-12-01 to 2026-02-01" in rows[0][14]

    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE transactions_all SET filed_date_iso='2026-02-15' WHERE TRAN_ID='200'")
    timing = {**form, "rule_id": "recorded_filing_after_due_date"}
    late = reporting_review._query(timing)
    assert len(late) == 1
    assert late[0][5] == "2026-02-15"
    assert late[0][13] == 10
    for change in ("is_complete=0", "is_complete=1,is_deleted=1", "is_deleted=0,FILER_ID='8'"):
        with sqlite3.connect(path) as conn:
            conn.execute(f"UPDATE transactions_all SET {change} WHERE TRAN_ID='200'")
        assert reporting_review._query(form) == []
        uncertain = reporting_review._query(timing)
        assert uncertain[0][4] == "review"
        assert "no verified original" in uncertain[0][14]


def test_legacy_terminal_deletion_and_unchanged_amount(tmp_path, monkeypatch):
    path = tmp_path / "legacy.db"
    _database(path)
    with sqlite3.connect(path) as conn:
        conn.execute("""
            UPDATE transactions SET contributor_payee_norm='donor old',
              CONTRIBUTOR_PAYEE='DONOR OLD', amount_num=100 WHERE TRAN_ID='201'
        """)
        conn.execute("""
            INSERT INTO transactions VALUES
                (5,'102','100','Deleted','2026-01-01','2026-08-01','2026-01-15',
                '9','Test Committee','Cash Contribution',500,'donor one','Donor One')
        """)
    monkeypatch.setattr(cfor.common, "DB_PATH", path)
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(tmp_path / "reviews.db"))
    form = {"filer_ids": "9", "min_amount_change": "0"}
    results = reporting_review._query(form)
    assert {r[8] for r in results} == {"101", ""}


def test_excluded_timing_rows_do_not_fill_the_result_limit(tmp_path, monkeypatch):
    path = tmp_path / "timing.db"
    _database(path)
    monkeypatch.setattr(cfor.common, "DB_PATH", path)
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(tmp_path / "reviews.db"))
    form = {"filer_ids": "9", "rule_id": "recorded_filing_after_due_date"}
    full = reporting_review._query(form)
    assert len(full) == 2
    monkeypatch.setattr(reporting_review, "all_excluded_ids", lambda module: {full[0][-2]})
    assert reporting_review._query({**form, "max_rows": "1"}) == [full[1]]


def test_linked_committee_and_purpose_revisions_preserve_pair_and_reject_unknown(tmp_path, monkeypatch):
    path = tmp_path / "revised.db"
    _database(path)
    monkeypatch.setattr(cfor.common, "DB_PATH", path)
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(tmp_path / "reviews.db"))
    form = {"filer_ids": "9", "rule_id": "amended_committee_or_purpose"}
    with sqlite3.connect(path) as conn:
        conn.executescript("""
          ALTER TABLE transactions RENAME TO transactions_all;
          ALTER TABLE transactions_all ADD is_complete INTEGER DEFAULT 1;
          ALTER TABLE transactions_all ADD is_deleted INTEGER DEFAULT 0;
          ALTER TABLE transactions_all ADD source_transaction_history_id TEXT;
          ALTER TABLE transactions_all ADD contributor_payee_committee_id TEXT;
          ALTER TABLE transactions_all ADD purpose_codes TEXT;
          UPDATE transactions_all SET contributor_payee_committee_id='35', purpose_codes='Rent'
          WHERE TRAN_ID='200';
          UPDATE transactions_all SET contributor_payee_committee_id='26', purpose_codes='Printing',
            source_transaction_history_id='200' WHERE TRAN_ID='201';
          CREATE VIEW transactions AS SELECT * FROM transactions_all WHERE TRAN_ID='201';
        """)
    row, = reporting_review._query(form)
    assert row[8] == "200, 201" and "35 to 26" in row[14] and "Rent to Printing" in row[14]
    all_results = reporting_review._query({"filer_ids": "9"})
    assert sum(row[8] == "200, 201" and "Rent to Printing" in row[14] for row in all_results) == 1
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE transactions_all SET ORIGINAL_ID='99' WHERE TRAN_ID='200'")
    assert reporting_review._query(form) == []
    with sqlite3.connect(path) as conn:
        conn.execute("""UPDATE transactions_all SET ORIGINAL_ID='200', purpose_codes='',
                         contributor_payee_committee_id=NULL WHERE TRAN_ID='200'""")
    assert reporting_review._query(form) == []
