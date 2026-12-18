from __future__ import annotations

import csv
import importlib.util
import json
import sqlite3
import subprocess
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
BUILD_SCRIPT = PROJECT_ROOT / "scripts" / "build_database.py"


def _load_builder():
    spec = importlib.util.spec_from_file_location("cfor_build_database", BUILD_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _database_row(headers: list[str], **values: str) -> list[str]:
    row = {header: "" for header in headers}
    row.update(values)
    return [row[header] for header in headers]


def test_full_database_extract_preserves_and_scopes_rows(tmp_path: Path):
    builder = _load_builder()
    headers = list(builder.DATABASE_EXPORT_HEADERS)
    source_path = tmp_path / "full_extract.csv"
    rows = [
        _database_row(
            headers,
            TRAN_RSN="1",
            FILER_RSN="101",
            FILER_ID="1001",
            TRAN_RSN_ORIG="1",
            TRAN_DATE="01/02/2008",
            TRAN_AMT="100.00",
            CESTAT_CD="ORIG",
            STAT_DESCR="Original",
            PROCSTAT_CD="C",
            PROC_STATUS_DESCR="Complete",
            TRANTYPE_CD="C",
            TRANTYPE_DESCR="Contribution",
            SUBTYPE_CD="CASH",
            SUBTYPE_DESCR="Cash Contribution",
            FILER_NAME="Example Committee",
            CONT_PAYEE_NAME="O\x92Brien",
            BOOK_TYPE="Individual",
        ),
        _database_row(
            headers,
            TRAN_RSN="346819",
            FILER_RSN="102",
            FILER_ID="1002",
            TRAN_RSN_ORIG="346819",
            TRAN_DATE="6/4/0200",
            ATTEST_DATE="07/03/2008 12:00:00 AM",
            FILED_DATE="07/03/2008 12:00:00 AM",
            TRAN_AMT="-5.00",
            CESTAT_CD="ORIG",
            STAT_DESCR="Original",
            PROCSTAT_CD="F",
            PROC_STATUS_DESCR="Filed",
            TRANTYPE_CD="C",
            TRANTYPE_DESCR="Contribution",
            SUBTYPE_CD="CASH",
            SUBTYPE_DESCR="Cash Contribution",
            FILER_NAME="Incomplete Committee",
            CONT_PAYEE_NAME="Source Value",
            BOOK_TYPE="Individual",
        ),
        _database_row(
            headers,
            TRAN_RSN="3",
            FILER_RSN="103",
            FILER_ID="1003",
            TRAN_RSN_ORIG="3",
            TRAN_DATE="01/04/2009",
            TRAN_AMT="20.00",
            CESTAT_CD="ORIG",
            STAT_DESCR="Original",
            PROCSTAT_CD="C",
            PROC_STATUS_DESCR="Complete",
            TRANTYPE_CD="E",
            TRANTYPE_DESCR="Expenditure",
            SUBTYPE_CD="CASH",
            SUBTYPE_DESCR="Cash Expenditure",
            FILER_NAME="Later Deleted Committee",
            CONT_PAYEE_NAME="Later Deleted Payee",
            BOOK_TYPE="Business Entity",
        ),
        _database_row(
            headers,
            TRAN_RSN="4",
            FILER_RSN="103",
            FILER_ID="1003",
            TRAN_HIST_RSN="3",
            TRAN_RSN_ORIG="3",
            TRAN_DATE="01/04/2009",
            TRAN_AMT="20.00",
            CESTAT_CD="DEL",
            STAT_DESCR="Deleted",
            PROCSTAT_CD="C",
            PROC_STATUS_DESCR="Complete",
            TRANTYPE_CD="E",
            TRANTYPE_DESCR="Expenditure",
            SUBTYPE_CD="CASH",
            SUBTYPE_DESCR="Cash Expenditure",
            FILER_NAME="Later Deleted Committee",
            CONT_PAYEE_NAME="Later Deleted Payee",
            BOOK_TYPE="Business Entity",
        ),
    ]
    with source_path.open("w", encoding="latin-1", newline="") as handle:
        writer = csv.writer(handle, quotechar="'", doublequote=True)
        writer.writerow(headers)
        writer.writerows(rows)

    db_path = tmp_path / "rebuilt.db"
    qa_dir = tmp_path / "qa"
    completed = subprocess.run(
        [
            sys.executable,
            str(BUILD_SCRIPT),
            "--input",
            str(source_path),
            "--db",
            str(db_path),
            "--bad-dir",
            str(qa_dir),
        ],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert db_path.exists()
    assert not db_path.with_name(f"{db_path.name}.building").exists()

    with sqlite3.connect(db_path) as conn:
        manifest = conn.execute(
            "SELECT source_filename, source_format, source_encoding, valid_rows, LENGTH(sha256) "
            "FROM source_file_manifest"
        ).fetchone()
        assert manifest == ("full_extract.csv", "database", "latin-1", 4, 64)
        assert conn.execute("SELECT COUNT(*) FROM transactions_all").fetchone()[0] == 4
        assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM transactions_non_deleted").fetchone()[0] == 2
        deleted_chain_flags = conn.execute(
            "SELECT TRAN_ID, is_current_version, is_default_visible "
            "FROM transactions_all WHERE ORIGINAL_ID = '3' ORDER BY CAST(TRAN_ID AS INTEGER)"
        ).fetchall()
        assert deleted_chain_flags == [("3", 0, 0), ("4", 1, 0)]
        assert conn.execute(
            "SELECT COUNT(*) FROM transactions_non_deleted WHERE ORIGINAL_ID = '3'"
        ).fetchone()[0] == 0
        raw_date = conn.execute(
            "SELECT TRAN_DATE FROM transactions_raw WHERE TRAN_ID = '346819'"
        ).fetchone()[0]
        corrected = conn.execute(
            "SELECT tran_date_iso, tran_date_was_corrected FROM transactions_all WHERE TRAN_ID = '346819'"
        ).fetchone()
        assert raw_date == "6/4/0200"
        assert corrected == ("2008-06-04", 1)
        raw_name = conn.execute(
            "SELECT CONT_PAYEE_NAME FROM transactions_raw WHERE TRAN_ID = '1'"
        ).fetchone()[0]
        clean_name = conn.execute(
            "SELECT CONTRIBUTOR_PAYEE FROM transactions_all WHERE TRAN_ID = '1'"
        ).fetchone()[0]
        assert raw_name == "O\x92Brien"
        assert clean_name == "O’Brien"
        assert conn.execute(
            "SELECT source_filer_rsn FROM transactions_all WHERE TRAN_ID = '1'"
        ).fetchone()[0] == "101"

    qa_report = json.loads(db_path.with_suffix(".qa_report.json").read_text(encoding="utf-8"))
    assert qa_report["validation"]["passed"] is True
    assert (qa_dir / "transaction_date_corrections.csv").exists()


def test_reviewed_year_expansion_does_not_guess_ambiguous_years():
    builder = _load_builder()
    assert builder._reviewed_year_expansion("06/01/0004").isoformat() == "2004-06-01"
    assert builder._reviewed_year_expansion("06/01/0208").isoformat() == "2008-06-01"
    assert builder._reviewed_year_expansion("06/01/0016") is None
    assert builder._reviewed_year_expansion("06/01/1970") is None
    assert builder._reviewed_year_expansion("06/01/1998") is None


def test_copy_supplemental_data_preserves_source_tables_indexes_and_views(tmp_path: Path):
    builder = _load_builder()
    old_db = tmp_path / "old.db"
    with sqlite3.connect(old_db) as conn:
        conn.executescript(
            """
            CREATE TABLE campaign_finance_penalties (case_number TEXT PRIMARY KEY, filer_id TEXT);
            CREATE INDEX idx_penalty_filer ON campaign_finance_penalties(filer_id);
            INSERT INTO campaign_finance_penalties VALUES ('A-1', '99');
            CREATE TABLE cfor_data_imports (dataset_name TEXT PRIMARY KEY, source_filename TEXT);
            INSERT INTO cfor_data_imports VALUES ('penalties', 'penalties.csv');
            CREATE TABLE committee_statements (statement_id INTEGER PRIMARY KEY, committee_id TEXT);
            INSERT INTO committee_statements VALUES (1, '99');
            CREATE TABLE committee_statement_people (
                statement_person_id INTEGER PRIMARY KEY,
                statement_id INTEGER,
                person_name TEXT
            );
            INSERT INTO committee_statement_people VALUES (1, 1, 'Example Person');
            CREATE VIEW v_current_committee_statements AS
            SELECT * FROM committee_statements;
            CREATE VIEW v_committee_statement_history AS
            SELECT s.statement_id, p.person_name
            FROM committee_statements AS s
            JOIN committee_statement_people AS p USING (statement_id);
            """
        )

    with sqlite3.connect(":memory:") as conn:
        report = builder.copy_supplemental_data(conn, old_db)
        assert report["tables"] == {
            "campaign_finance_penalties": 1,
            "cfor_data_imports": 1,
            "committee_statements": 1,
            "committee_statement_people": 1,
        }
        assert report["views"] == list(builder.SUPPLEMENTAL_SOURCE_VIEWS)
        assert conn.execute("SELECT filer_id FROM campaign_finance_penalties").fetchone()[0] == "99"
        assert conn.execute("SELECT person_name FROM v_committee_statement_history").fetchone()[0] == "Example Person"
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = 'idx_penalty_filer'"
        ).fetchone() == (1,)


def test_reviewed_secondary_date_migration_preserves_raw_value():
    builder = _load_builder()
    with sqlite3.connect(":memory:") as conn:
        conn.executescript(
            """
            CREATE TABLE transactions_all (
                source_record_id INTEGER PRIMARY KEY,
                TRAN_ID TEXT,
                OCCPTN_LTR_DATE TEXT,
                occptn_ltr_date_iso TEXT,
                quality_flags TEXT
            );
            INSERT INTO transactions_all VALUES (
                1, '5547936', '3/2/0202', '0202-03-02', 'other_date_issue'
            );
            CREATE TABLE transaction_date_field_issues (
                date_issue_id INTEGER PRIMARY KEY,
                source_record_id INTEGER NOT NULL,
                tran_id TEXT,
                field_name TEXT NOT NULL,
                raw_value TEXT,
                parsed_iso TEXT,
                issue_type TEXT NOT NULL,
                note TEXT NOT NULL
            );
            INSERT INTO transaction_date_field_issues (
                source_record_id, tran_id, field_name, raw_value,
                parsed_iso, issue_type, note
            ) VALUES (1, '5547936', 'OCCPTN_LTR_DATE', '3/2/0202',
                      '0202-03-02', 'implausible_year', 'unresolved');
            """
        )
        report = builder.apply_reviewed_other_date_overrides(conn)
        assert len(report["applied"]) == 1
        assert len(report["skipped"]) == 5
        assert conn.execute(
            "SELECT OCCPTN_LTR_DATE, occptn_ltr_date_iso, quality_flags "
            "FROM transactions_all"
        ).fetchone() == (
            "3/2/0202",
            "2026-03-02",
            "other_date_issue;other_date_corrected",
        )
        assert conn.execute(
            "SELECT parsed_iso, effective_iso, correction_applied, method, confidence "
            "FROM transaction_date_field_issues"
        ).fetchone() == (
            "0202-03-02",
            "2026-03-02",
            1,
            "reviewed_row_context",
            "high",
        )
