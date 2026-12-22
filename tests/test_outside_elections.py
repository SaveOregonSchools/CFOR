"""Historical recipient scope for Outside Money."""

import sqlite3

import pytest

from cfor.queries._outside_elections import election_filter, render_election_fields


@pytest.fixture
def history():
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
        CREATE TABLE transactions (id INTEGER PRIMARY KEY, FILER_ID TEXT, tran_date_iso TEXT);
        INSERT INTO transactions (FILER_ID, tran_date_iso) VALUES
            ('7','2024-04-30'), ('7','2024-05-01'), ('7','2024-05-02'), ('7','2024-05-03'),
            ('7','2024-05-04'), ('7',NULL), ('8','2024-05-01'), ('9','2024-05-01');
        CREATE TABLE committee_statements (
            committee_id TEXT, committee_type TEXT, status TEXT, statement_type TEXT,
            effective_at TEXT, expiration_at TEXT, election TEXT, office_district_position TEXT
        );
        INSERT INTO committee_statements VALUES
            ('7','CC','Approved','Original','2024-05-01 10:00','2024-05-03 20:00',
             '2024 Primary Election','State Representative 12th District'),
            ('7','CC','Approved','Amendment','2024-05-02 16:30','2024-05-04 00:00',
             '2024 General Election','State Senator 8th District'),
            ('7','CC','Pending','Amendment','2024-05-03 11:00',NULL,
             '2024 General Election','Governor statewide'),
            ('7','CC','Approved','Discontinuation','2024-05-04 00:00','2024-05-04 00:00',
             '2024 General Election','State Senator 8th District'),
            ('8','PAC','Approved','Original','2022-10-01 14:03',NULL,NULL,NULL),
            ('9','CPC','Approved','Original','2024-01-12 12:00',NULL,'','');
    """)
    try:
        yield conn
    finally:
        conn.close()


def _ids(conn, **filters):
    sql, params = election_filter(conn, filters)
    return [row[0] for row in conn.execute(
        f"SELECT t.id FROM transactions t WHERE {sql} ORDER BY t.id", params
    )]


def test_change_day_uses_latest_approved_statement_without_duplicate_receipts(history):
    assert _ids(history, committee_type="CC") == [2, 3, 4]
    assert _ids(history, election="Primary") == [2]
    assert _ids(history, election="2024 general", office=" SENATOR ", committee_type="CC") == [3, 4]
    assert _ids(history, election="general", office="Representative") == []
    assert _ids(history, office="Governor") == []


def test_committee_types_missing_fields_and_literal_search(history):
    assert _ids(history, committee_type="PAC") == [7]
    assert _ids(history, committee_type="CPC") == [8]
    assert _ids(history, committee_type="PAC", election="2024") == []
    assert _ids(history, election="%") == []
    assert _ids(history, office="' OR 1=1 --") == []
    with pytest.raises(ValueError, match="committee type"):
        _ids(history, committee_type="unexpected")


@pytest.mark.parametrize("setup", ["DROP TABLE committee_statements", "DELETE FROM committee_statements"])
def test_missing_statements_do_not_widen_a_filtered_search(history, setup):
    history.execute(setup)
    assert _ids(history, election=" ") == list(range(1, 9))
    with pytest.raises(RuntimeError, match="Statement of Organization"):
        _ids(history, election="2024")


def test_election_fields_remember_and_escape_values():
    html = render_election_fields({
        "committee_type": "PAC", "election": "2024 General", "office": '"><script>',
    })
    assert 'value="PAC" selected' in html
    assert 'value="2024 General"' in html
    assert "&quot;&gt;&lt;script&gt;" in html
    assert "<script>" not in html
