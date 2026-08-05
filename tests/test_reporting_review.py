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
    assert all(row[0] == "2026.08-v1" for row in late)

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
