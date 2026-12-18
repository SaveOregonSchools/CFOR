import sqlite3
from contextlib import closing

import pytest

import cfor.common
from cfor.queries import amended_transaction_chains as chains


@pytest.fixture
def history(tmp_path, monkeypatch):
    path = tmp_path / "history.db"
    monkeypatch.setattr(cfor.common, "DB_PATH", path)
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE transactions_all (
                TRAN_ID TEXT, ORIGINAL_ID TEXT, TRAN_STATUS, tran_date_iso TEXT,
                FILER_ID TEXT, FILER, CONTRIBUTOR_PAYEE, BOOK_TYPE, SUBTYPE,
                amount_num REAL DEFAULT 1234.5, aggregate_amount_num REAL DEFAULT 2000,
                transaction_direction, CONTRIBUTOR_PAYEE_COMMITTEE_ID, EMP_NAME,
                OCCPTN_TXT, CITY, STATE, zip5, ADDR_LINE1, ADDR_LINE2, PURPOSE_CODES,
                PURP_DESC, filed_date_iso, source_line_number, source_process_status,
                is_deleted, is_complete, is_active_current, is_default_visible,
                contributor_payee_norm, contributor_payee_name_norm DEFAULT 'casey smith'
            );
            CREATE INDEX original_id ON transactions_all(ORIGINAL_ID);
            CREATE INDEX filer_id ON transactions_all(FILER_ID);
            CREATE VIEW transactions AS SELECT * FROM transactions_all WHERE is_default_visible;
            CREATE VIEW transactions_non_deleted AS
                SELECT * FROM transactions_all WHERE is_active_current;
            INSERT INTO transactions_all
                (TRAN_ID, ORIGINAL_ID, FILER_ID, tran_date_iso, SUBTYPE,
                 is_active_current, is_default_visible)
            VALUES
                ('3', '1', '20', '2026-01-03', 'Cash Expenditure', 1, 1),
                ('2', '1', '10', '2026-01-02', 'Cash Contribution', 0, 0),
                ('1', '1', '10', '2026-01-01', 'Cash Contribution', 0, 0),
                ('4', '4', '20', '2026-01-03', 'Cash Expenditure', 1, 1),
                ('5', '',  '20', NULL, NULL, 0, 0),
                ('6', '',  '20', NULL, NULL, 1, 0),
                ('7', NULL,'20', NULL, NULL, 1, 1),
                ('8', NULL,'20', NULL, NULL, 1, 1);
        """)


@pytest.mark.parametrize("form, ids", [
    ({}, ["5", "6", "1", "2", "3"]),
    ({"record_scope": "non_deleted"}, ["6", "3"]),
    ({"record_scope": "default"}, ["3"]),
    ({"filer_ids": "20"}, ["5", "6", "3"]),
    ({"filer_ids": "20", "record_scope": "default"}, ["3"]),
    ({"original_ids": "1,4", "record_scope": "non_deleted"}, ["3"]),
    ({"start_date": "2026-01-02", "end_date": "2026-01-03"}, ["2", "3"]),
    ({"subtype": "Cash Expenditure", "contributor_payee": "Casey Q Smith"}, ["3"]),
])
def test_filters_narrow_rows_but_counts_always_use_full_history(history, form, ids):
    headers, rows = chains.run(form)
    assert [r[1] for r in rows] == ids
    assert all(len(r) == len(headers) == 28 for r in rows)
    assert all(r[0] == ("2" if r[2] == "" else "3") for r in rows)
    assert rows[0][10:12] == ("1,234.50", "2,000.00")
    assert list(chains.export_rows(form)) == rows


def test_preview_and_interrupted_export_close_readers(history, monkeypatch):
    opened = []
    statements = []

    def connect():
        db = cfor.common.connect_ro()
        db.set_trace_callback(statements.append)
        opened.append(db)
        return db

    monkeypatch.setattr(chains, "connect_ro", connect)
    form = {"filer_ids": "20", "max_rows": "2"}
    headers, preview = chains.preview(form, 1)
    assert headers == chains.HEADERS
    assert statements[-1].strip().endswith("LIMIT 1")
    assert len(preview) == 1
    assert chains.preview(form, 10)[1] == list(chains.export_rows(form)) == chains.run(form)[1]
    assert statements[-1].strip().endswith("LIMIT 2")
    stream = chains.export_rows(form)
    assert next(stream) == preview[0]
    stream.close()
    for db in opened:
        with pytest.raises(sqlite3.ProgrammingError):
            db.execute("SELECT 1")
