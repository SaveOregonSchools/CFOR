import sqlite3

import cfor.common
from cfor.investigation_schema import create_investigation_tables
from cfor.queries import committee_activity_patterns


TRANSACTIONS_SQL = """
CREATE TABLE transactions (
    source_line_number INTEGER,
    TRAN_ID TEXT,
    ORIGINAL_ID TEXT,
    TRAN_STATUS TEXT,
    tran_date_iso TEXT,
    FILER_ID TEXT,
    FILER TEXT,
    CONTRIBUTOR_PAYEE TEXT,
    CONTRIBUTOR_PAYEE_COMMITTEE_ID TEXT,
    amount_num REAL,
    SUBTYPE TEXT,
    transaction_direction TEXT,
    filed_date_iso TEXT,
    ATTEST_BY_NAME TEXT,
    FILED_BY_NAME TEXT
)
"""


def _edge(conn, line, transaction_id, date, target_id, target_name, amount):
    conn.execute(
        "INSERT INTO transactions VALUES (?, ?, ?, 'Original', ?, '1', 'Committee A', ?, ?, ?, 'Cash Expenditure', 'money_out', ?, 'Shared Treasurer', 'Shared Treasurer')",
        (line, transaction_id, transaction_id, date, target_name, target_id, amount, f"{date} 12:00:00"),
    )


def test_repeated_amount_and_hub_spoke_detectors(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "activity.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(TRANSACTIONS_SQL)
        conn.execute(
            "CREATE TABLE filers (filer_id TEXT PRIMARY KEY, filer TEXT, filer_norm TEXT, transaction_count INTEGER, first_tran_date TEXT, last_tran_date TEXT, total_money_in REAL, total_money_out REAL)"
        )
        conn.execute(
            "INSERT INTO filers VALUES ('1', 'Committee A', 'committee a', 6, '2023-01-01', '2025-01-03', 0, 3300)"
        )
        _edge(conn, 1, "100", "2023-01-01", "2", "Committee B", 100)
        _edge(conn, 2, "200", "2024-01-01", "2", "Committee B", 100)
        _edge(conn, 3, "301", "2025-01-01", "2", "Committee B", 1000)
        _edge(conn, 4, "302", "2025-01-02", "3", "Committee C", 1000)
        _edge(conn, 5, "303", "2025-01-03", "4", "Committee D", 1000)
        create_investigation_tables(conn)

    monkeypatch.setattr(cfor.common, "DB_PATH", db_path)
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(tmp_path / "reviews.db"))
    common_form = {
        "committee_id": "1",
        "min_amount": "50",
        "window_days": "7",
        "min_counterparties": "3",
        "change_multiple": "2",
        "max_rows": "20",
    }
    repeated = committee_activity_patterns._query(
        {**common_form, "pattern_type": "repeated_amount"}
    )
    assert len(repeated) == 1
    assert repeated[0][1] == "Repeated-amount outbound burst"
    assert repeated[0][7] == 3
    assert repeated[0][9] == "1,000.00"
    assert repeated[0][-2]
    assert 'action="/reviews/save"' in repeated[0][-1]

    annual = committee_activity_patterns._query(
        {**common_form, "pattern_type": "annual_shift"}
    )
    assert len(annual) == 1
    assert annual[0][1] == "Annual committee-transfer activity shift"
    assert float(annual[0][11]) >= 2
