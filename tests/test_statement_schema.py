import csv
import sqlite3

import pytest

import cfor.common
from cfor.investigation_schema import create_investigation_tables
from cfor.queries import committee_statement_history
from cfor.queries.investigation_patterns import _shared_filing_people
from cfor.statement_schema import (
    EXPECTED_HEADERS,
    import_statements_of_organization,
)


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


def _write_csv(path, rows, headers=EXPECTED_HEADERS):
    with path.open("w", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def _row(committee_id, committee_name, person, *, expiration=""):
    return {
        "COMMITTEE_ID": committee_id,
        "COMMITEE_NAME": committee_name,
        "COMMITTEE_TYPE": "PAC",
        "STATUS": "Approved",
        "STATEMENT_TYPE": "Original",
        "EFFCTIVE_DATE": "1/2/2026 10:30",
        "EXPIRATION_DATE": expiration,
        "NAME": person,
        "ROLE": "Treasurer",
        "ELECTION": "",
        "OFF_DIST_POST": "",
        "CAND_PARTY": "",
    }


def test_statement_import_deduplicates_and_records_provenance(tmp_path) -> None:
    csv_path = tmp_path / "statements.csv"
    first = _row("1", " Committee One ", "Shared Person", expiration="2/1/2026 9:00")
    second = _row("1", "Committee One", "New Treasurer")
    second["STATEMENT_TYPE"] = "Amendment"
    second["EFFCTIVE_DATE"] = "2/1/2026 9:00"
    _write_csv(csv_path, [first, first, second])

    with sqlite3.connect(tmp_path / "test.db") as conn:
        conn.execute("CREATE TABLE filers (filer_id TEXT PRIMARY KEY)")
        conn.execute("INSERT INTO filers VALUES ('1')")
        stats = import_statements_of_organization(conn, csv_path)

        assert stats["source_rows"] == 3
        assert stats["statements"] == 2
        assert stats["people"] == 2
        assert stats["duplicate_rows_skipped"] == 1
        assert stats["matched_filers"] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM v_current_committee_statements"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT committee_name FROM committee_statements ORDER BY statement_id LIMIT 1"
        ).fetchone()[0] == "Committee One"
        assert conn.execute(
            "SELECT source_occurrences FROM committee_statement_people ORDER BY statement_person_id LIMIT 1"
        ).fetchone()[0] == 2
        assert conn.execute(
            "SELECT source_row_count FROM cfor_data_imports WHERE dataset_name = 'oregon_statements_of_organization'"
        ).fetchone()[0] == 3


def test_statement_roles_feed_shared_person_clues(tmp_path) -> None:
    csv_path = tmp_path / "statements.csv"
    _write_csv(
        csv_path,
        [
            _row("1", "Committee One", "Shared Treasurer"),
            _row("2", "Committee Two", "Shared Treasurer"),
        ],
    )

    with sqlite3.connect(tmp_path / "test.db") as conn:
        conn.execute(TRANSACTIONS_SQL)
        import_statements_of_organization(conn, csv_path)
        counts = create_investigation_tables(conn)

        assert counts["statement_person_relationships"] == 2
        assert _shared_filing_people(
            conn,
            ["1", "2"],
            "2026-03-01",
            "2026-03-02",
            {},
        ) == "Shared Treasurer"


def test_statement_history_query_filters_current_roles(tmp_path, monkeypatch) -> None:
    csv_path = tmp_path / "statements.csv"
    _write_csv(
        csv_path,
        [
            _row("1", "Committee One", "Former Treasurer", expiration="2/1/2026 9:00"),
            _row("2", "Committee Two", "Current Treasurer"),
        ],
    )
    db_path = tmp_path / "test.db"
    with sqlite3.connect(db_path) as conn:
        import_statements_of_organization(conn, csv_path)

    monkeypatch.setattr(cfor.common, "DB_PATH", db_path)
    rows = committee_statement_history._query(
        {"person_name": "treasurer", "current_only": "1", "max_rows": "20"}
    )

    assert len(rows) == 1
    assert rows[0][0] == "2"
    assert rows[0][6] == "Current Treasurer"


def test_statement_import_rejects_changed_schema(tmp_path) -> None:
    csv_path = tmp_path / "statements.csv"
    headers = [*EXPECTED_HEADERS]
    headers[1] = "COMMITTEE_NAME"
    _write_csv(csv_path, [], headers=headers)

    with sqlite3.connect(tmp_path / "test.db") as conn:
        with pytest.raises(ValueError, match="headers do not match"):
            import_statements_of_organization(conn, csv_path)
