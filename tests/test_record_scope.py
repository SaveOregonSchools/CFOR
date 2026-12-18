import sqlite3

import cfor.common
from cfor.queries import filer_money_flow_summary, transactions_search


def _scope_database(path) -> None:
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """
            CREATE TABLE transactions_all (
                FILER_ID TEXT,
                FILER TEXT,
                CONTRIBUTOR_PAYEE TEXT,
                transaction_direction TEXT,
                amount_num REAL,
                is_deleted INTEGER,
                is_complete INTEGER,
                is_default_visible INTEGER
            );
            CREATE VIEW transactions AS
            SELECT * FROM transactions_all WHERE is_default_visible = 1;
            CREATE VIEW transactions_non_deleted AS
            SELECT * FROM transactions_all WHERE is_deleted = 0;
            """
        )
        conn.executemany(
            "INSERT INTO transactions_all VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("1", "Committee", "Counterparty", "money_in", 10, 0, 1, 1),
                ("1", "Committee", "Counterparty", "money_in", 20, 0, 0, 0),
                ("1", "Committee", "Counterparty", "money_in", 30, 1, 1, 0),
            ],
        )


def test_money_flow_summary_honors_each_record_scope(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "scope.db"
    _scope_database(db_path)
    monkeypatch.setattr(cfor.common, "DB_PATH", db_path)

    base = {"filer_ids": "1", "direction": "", "max_rows": "10"}
    expected = {
        "default": ("1", "10.00"),
        "non_deleted": ("2", "30.00"),
        "all": ("3", "60.00"),
    }
    for scope, totals in expected.items():
        rows = filer_money_flow_summary._query({**base, "record_scope": scope})
        assert len(rows) == 1
        assert rows[0][4:] == totals


def test_changed_transaction_subquery_always_uses_full_history() -> None:
    for scope in ("default", "non_deleted", "all"):
        where_sql, _ = transactions_search._build_where(
            {"changed_transactions": "1", "record_scope": scope}
        )
        assert "FROM transactions_all" in where_sql


def test_amended_chains_default_to_full_history() -> None:
    assert cfor.common.transaction_source({}, default="all") == "transactions_all"
    assert cfor.common.transaction_source(
        {"record_scope": "default"}, default="all"
    ) == "transactions"


def test_transaction_search_formats_both_money_columns(monkeypatch) -> None:
    raw_row = [None] * len(transactions_search.HEADERS)
    raw_row[9] = 1234.5
    raw_row[10] = 1500
    raw_row[11] = "money_in"

    class FakeResult:
        def fetchall(self):
            return [tuple(raw_row)]

    class FakeConnection:
        def execute(self, _sql, _params):
            return FakeResult()

    monkeypatch.setattr(transactions_search, "connect_ro", FakeConnection)

    rows = transactions_search._query({"max_rows": "1"})
    assert rows[0][9] == "1,234.50"
    assert rows[0][10] == "1,500.00"
    assert rows[0][11] == "money_in"
