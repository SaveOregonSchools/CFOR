"""Regression checks for sorted transaction previews and streamed exports."""

import sqlite3
from contextlib import closing

import pytest

import cfor.common
from cfor.queries import (
    address_search,
    committee_transfers,
    contributor_payee_search_loose_person as contributors,
    transactions_search,
)


EXPLORERS = (transactions_search, contributors, address_search, committee_transfers)


@pytest.fixture
def transactions(tmp_path, monkeypatch):
    path = tmp_path / "search.db"
    monkeypatch.setattr(cfor.common, "DB_PATH", path)
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE transactions_all (
                source_record_id INTEGER PRIMARY KEY,
                TRAN_ID TEXT, ORIGINAL_ID TEXT, TRAN_STATUS TEXT, tran_date_iso,
                FILER_ID TEXT DEFAULT '10', FILER, CONTRIBUTOR_PAYEE, BOOK_TYPE,
                SUBTYPE, amount_num REAL, aggregate_amount_num REAL DEFAULT 1234.5,
                transaction_direction, CONTRIBUTOR_PAYEE_COMMITTEE_ID TEXT DEFAULT '20',
                EMP_NAME, OCCPTN_TXT, CITY, STATE, zip5, ADDR_LINE1, ADDR_LINE2,
                PURPOSE_CODES, PURP_DESC, filed_date_iso, source_line_number,
                source_process_status, is_deleted, is_complete,
                addr_house_number, addr_predir, addr_street_name, addr_street_type,
                addr_postdir, addr_unit_type, addr_unit_number, addr_parse_confidence,
                is_default_visible, is_active_current, is_committee_transaction DEFAULT 1,
                contributor_payee_norm TEXT, contributor_payee_name_norm TEXT,
                city_norm TEXT, address_full_norm TEXT, emp_name_norm TEXT, occupation_norm TEXT
            );
            CREATE INDEX idx_tran_date ON transactions_all(tran_date_iso);
            CREATE INDEX chains ON transactions_all(ORIGINAL_ID);
            CREATE INDEX names ON transactions_all(contributor_payee_norm);
            CREATE INDEX people ON transactions_all(contributor_payee_name_norm);
            CREATE VIEW transactions AS
                SELECT * FROM transactions_all WHERE is_default_visible = 1;
            CREATE VIEW transactions_non_deleted AS
                SELECT * FROM transactions_all WHERE is_active_current = 1;
            INSERT INTO transactions_all
                (TRAN_ID, ORIGINAL_ID, tran_date_iso, amount_num, is_default_visible,
                 is_active_current, contributor_payee_norm, contributor_payee_name_norm)
            VALUES
                ('1', '1', '2025-01-01',  60, 0, 0, 'jane public', 'jane public'),
                ('2', '1', '2025-02-02',  50, 1, 1, 'jane q public', 'jane public'),
                ('3', '3', '2025-02-02',  50, 1, 1, 'public jane', 'public jane'),
                ('4', '4', '2025-02-02',  80, 1, 1, 'Jane Q PUBLIC', 'jane public'),
                ('5', '5', '2025-03-01',  10, 0, 1, 'janet', 'janet'),
                ('6', '',  '',            10, 1, 1, 'second', 'second'),
                ('7', '',  20241001,      10, 1, 1, NULL, NULL),
                ('8', NULL, NULL,         10, 1, 1, 'last', 'last'),
                ('9', '9', '2024-01-01',  10, 1, 1, 'outside', 'outside');
            UPDATE transactions_all SET is_committee_transaction = 0 WHERE TRAN_ID = '9';
            UPDATE transactions_all SET city_norm = 'east field', address_full_norm = '24 first ave',
                addr_street_name = 'first',
                emp_name_norm = 'school district', occupation_norm = 'teacher'
                WHERE TRAN_ID IN ('1', '2', '5');
        """)
    return path


@pytest.mark.parametrize("module", EXPLORERS)
def test_preview_limit_export_and_sort(transactions, module, monkeypatch):
    statements = []
    connections = []

    def traced_connection():
        conn = cfor.common.connect_ro()
        conn.set_trace_callback(statements.append)
        connections.append(conn)
        return conn

    monkeypatch.setattr(module, "connect_ro", traced_connection)
    form = {"_limit": "1", "max_rows": "6"}
    headers, preview = module.preview(form, 2)
    assert statements[-1].endswith("LIMIT 2")
    assert [row[0] for row in preview] == ["4", "3"]
    assert preview[0][9:11] == ("80.00", "1,234.50")
    assert len(headers) == len(preview[0]) == (35 if module is address_search else 27)
    assert module.preview({"max_rows": "1"}, 2)[1] == preview[:1]
    expected = ["4", "3", "2"]
    if module is not committee_transfers:
        expected.append("9")
    expected.extend(["6", "7", "8"])
    assert [row[0] for row in module.run({})[1]] == expected
    assert [row[0] for row in module.export_rows(form)] == expected[:6]
    stream = module.export_rows(form)
    assert next(stream) == preview[0]
    stream.close()
    for conn in connections:
        with pytest.raises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")


@pytest.mark.parametrize("scope", ["default", "non_deleted", "all"])
@pytest.mark.parametrize("changed", ["0", "1"])
def test_changed_history_matches_original_grouping(transactions, scope, changed):
    form = {"record_scope": scope, "changed_transactions": changed}
    source = cfor.common.transaction_source(form)
    condition = "> 1" if changed == "1" else "= 1"
    with closing(cfor.common.connect_ro()) as conn:
        expected = conn.execute(f"""
            SELECT TRAN_ID FROM {source} WHERE ORIGINAL_ID IN (
                SELECT ORIGINAL_ID FROM transactions_all GROUP BY ORIGINAL_ID
                HAVING COUNT(*) {condition}
            ) ORDER BY tran_date_iso DESC, amount_num DESC, TRAN_ID DESC
        """).fetchall()
    assert [row[0] for row in transactions_search.run(form)[1]] == [row[0] for row in expected]


def test_recent_window_preserves_ties_and_falls_back_for_exports(transactions, monkeypatch):
    from cfor.queries import _transaction_search

    monkeypatch.setattr(_transaction_search, "_RECENT_OFFSET", 2)
    statements = []

    def traced_connection():
        conn = cfor.common.connect_ro()
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(transactions_search, "connect_ro", traced_connection)
    form = {"min_amount": "1", "max_rows": "7"}
    # The three tied dates straddle the offset. The first row by amount must win.
    assert [r[0] for r in transactions_search.preview(form, 2)[1]] == ["4", "3"]
    assert "OFFSET 2" in statements[-1]
    assert [r[0] for r in transactions_search.export_rows(form)] == ["4", "3", "2", "9", "6", "7", "8"]
    assert "OFFSET 2" not in statements[-1]
    # Neither value of the changed flag can admit a NULL original ID.
    for changed in ("0", "1"):
        rows = transactions_search.run({**form, "changed_transactions": changed})[1]
        assert all(row[1] is not None for row in rows)


@pytest.mark.parametrize("module, form, expected", [
    (contributors, {"contributor_payee": "Jane Public; second\nJane Public"}, ["4", "2", "6"]),
    (contributors, {"contributor_payee": "Jane Q", "name_mode": "text", "search_type": "starts_with"}, ["4", "2"]),
    (contributors, {"contributor_payee": "Public", "search_type": "ends_with"}, ["4", "2"]),
    (contributors, {"contributor_payee": "Jane Public", "search_type": "exact", "name_mode": "text"}, []),
    (contributors, {"contributor_payee": "Jane Public", "search_type": "exact", "name_mode": "name"}, ["4", "2"]),
    (contributors, {"contributor_payee": "Jane Public", "name_mode": "loose_person"}, ["4", "3", "2"]),
    (contributors, {"contributor_payee": "Jane Q Public;second", "name_mode": "loose_person"}, ["4", "3", "2", "6"]),
    (contributors, {"contributor_payee": "Jane Public", "record_scope": "all"}, ["4", "2", "1"]),
    (address_search, {"full_address": "First", "city": "field", "record_scope": "non_deleted"}, ["5", "2"]),
    (address_search, {"street_name": "Fir", "record_scope": "all"}, ["5", "2", "1"]),
    (transactions_search, {"employer": "School", "occupation": "teach", "city": "east"}, ["2"]),
    (transactions_search, {"contributor_payee": "Jane Public", "changed_transactions": "1"}, ["2"]),
    (committee_transfers, {"contributor_payee": "Jane Public", "filer_ids": "10,10",
                           "other_committee_ids": "20", "min_amount": "60"}, ["4"]),
])
def test_text_filters_and_scopes(transactions, module, form, expected):
    assert [row[0] for row in module.export_rows(form)] == expected
    assert [row[0] for row in module.preview(form, 2)[1]] == expected[:2]
