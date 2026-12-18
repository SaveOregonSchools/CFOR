import sqlite3

import cfor.common
from cfor.penalty_schema import import_penalty_notices
from cfor.queries import penalty_notices


CSV_TEXT = """Case #,Filer Name,Filer ID,Violation,Penalty,Status,Final Order Issue Date,Violation Month,Violation Year
2026-0001,Committee One,101,Late,$125.50,Case Closed - Payment Received,05/01/2026,January,2026
2026-0002,Committee Two,202,Insufficient,$75.00,Case Closed - No Violation,05/02/2026,February,2026
"""


def test_penalty_import_and_search(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "penalties.db"
    csv_path = tmp_path / "penalties.csv"
    csv_path.write_text(CSV_TEXT, encoding="utf-8")
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE filers (
                filer_id TEXT PRIMARY KEY,
                filer TEXT,
                filer_norm TEXT,
                transaction_count INTEGER,
                first_tran_date TEXT,
                last_tran_date TEXT
            )
            """
        )
        conn.executemany(
            "INSERT INTO filers VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("101", "Committee One", "committee one", 12, "2024-01-01", "2026-01-01"),
                ("202", "Committee Two", "committee two", 8, "2025-01-01", "2026-02-01"),
            ],
        )
        stats = import_penalty_notices(conn, csv_path)

    assert stats["rows"] == 2
    assert stats["distinct_filers"] == 2
    assert stats["matched_filers"] == 2
    assert stats["penalty_total"] == 200.5

    monkeypatch.setattr(cfor.common, "DB_PATH", db_path)
    rows = penalty_notices._query(
        {"filer_name": "committee one", "violation": "Late", "max_rows": "10"}
    )
    assert len(rows) == 1
    assert rows[0][0] == "2026-0001"
    assert rows[0][4] == "125.50"
    assert rows[0][9] == 12


def test_multiple_names_per_id_keep_one_row_per_case(tmp_path, monkeypatch):
    from contextlib import closing

    path = tmp_path / "penalties.db"
    monkeypatch.setattr(cfor.common, "DB_PATH", path)
    source = tmp_path / "cases.csv"
    source.write_text(CSV_TEXT, encoding="utf-8")
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript("""
            CREATE TABLE filers(filer_id TEXT, filer_norm, transaction_count,
                                first_tran_date, last_tran_date);
            INSERT INTO filers VALUES
                ('101', 'old name', 7, '2023-01-01', '2024-01-01'),
                ('101', 'new name', 4, '2024-01-02', '2026-01-01');
        """)
        import_penalty_notices(conn, source)
    rows = list(penalty_notices.export_rows({}))
    assert len(rows) == 2
    assert rows[0][0] == "2026-0002" and rows[0][9:] == (0, None, None)
    assert rows[1][:2] == ("2026-0001", "Committee One")
    assert rows[1][9:] == (11, "2023-01-01", "2026-01-01")
    assert penalty_notices.preview({}, 1)[1] == rows[:1]
    for name in ("Committee One", "OLD name", "new name", "name"):
        assert penalty_notices.run({"filer_name": name})[1] == rows[1:]


def test_penalty_import_rejects_duplicate_cases(tmp_path) -> None:
    db_path = tmp_path / "penalties.db"
    csv_path = tmp_path / "duplicate.csv"
    csv_path.write_text(CSV_TEXT + CSV_TEXT.splitlines()[1] + "\n", encoding="utf-8")
    with sqlite3.connect(db_path) as conn:
        try:
            import_penalty_notices(conn, csv_path)
        except ValueError as exc:
            assert "duplicate Case #" in str(exc)
        else:
            raise AssertionError("Duplicate case number should have been rejected")
