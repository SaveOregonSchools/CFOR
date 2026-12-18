import sqlite3

import cfor.common
from cfor.investigation_schema import create_investigation_tables
from cfor.queries import coordination_patterns


TRANSACTIONS_SQL = """
CREATE TABLE transactions (
    source_line_number INTEGER, TRAN_ID TEXT, ORIGINAL_ID TEXT,
    TRAN_STATUS TEXT, tran_date_iso TEXT, FILER_ID TEXT, FILER TEXT,
    CONTRIBUTOR_PAYEE TEXT, CONTRIBUTOR_PAYEE_COMMITTEE_ID TEXT,
    amount_num REAL, SUBTYPE TEXT, transaction_direction TEXT,
    filed_date_iso TEXT, ATTEST_BY_NAME TEXT, FILED_BY_NAME TEXT
)
"""


def _edge(conn, line, transaction_id, date, source_id, target_id, amount):
    conn.execute(
        "INSERT INTO transactions VALUES (?, ?, ?, 'Original', ?, ?, ?, ?, ?, ?, "
        "'Cash Expenditure', 'money_out', ?, 'Shared Treasurer', 'Shared Treasurer')",
        (
            line, transaction_id, transaction_id, date, source_id,
            f"Committee {source_id}", f"Committee {target_id}", target_id,
            amount, f"{date} 12:00:00",
        ),
    )


def test_synchronized_and_pass_through_patterns(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "coordination.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(TRANSACTIONS_SQL)
        conn.execute("CREATE TABLE filers (filer_id TEXT PRIMARY KEY, filer TEXT)")
        conn.executemany(
            "INSERT INTO filers VALUES (?, ?)",
            [(str(value), f"Committee {value}") for value in range(1, 9)],
        )
        _edge(conn, 1, "101", "2026-01-01", "1", "2", 1000)
        _edge(conn, 2, "102", "2026-01-02", "5", "2", 1000)
        _edge(conn, 3, "103", "2026-01-03", "6", "2", 1000)
        _edge(conn, 4, "201", "2026-02-01", "1", "2", 3000)
        _edge(conn, 5, "202", "2026-02-02", "2", "3", 1500)
        _edge(conn, 6, "203", "2026-02-03", "2", "4", 1400)
        create_investigation_tables(conn)

    monkeypatch.setattr(cfor.common, "DB_PATH", db_path)
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(tmp_path / "reviews.db"))
    common = {
        "committee_id": "2",
        "start_date": "2026-01-01",
        "end_date": "2026-12-31",
        "min_amount": "500",
        "window_days": "7",
        "min_participants": "2",
        "min_coverage": "90",
        "max_coverage": "110",
        "max_rows": "20",
    }

    synchronized = coordination_patterns._query(
        {**common, "pattern_type": "synchronized_equal"}
    )
    assert synchronized
    assert synchronized[0][1] == "Synchronized equal-amount transfers"
    assert synchronized[0][8] == 4
    assert "Committee 1 (1)" in synchronized[0][7]
    assert synchronized[0][-2]

    pass_through = coordination_patterns._query(
        {**common, "pattern_type": "pass_through"}
    )
    assert len(pass_through) == 1
    assert pass_through[0][1] == "Rapid pass-through / dispersal"
    assert pass_through[0][12] == "96.7"
    assert "201" in pass_through[0][15]
