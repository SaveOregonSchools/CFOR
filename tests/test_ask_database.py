import sqlite3
import json

import pytest

import cfor.common
from cfor.queries import ask_database


def test_ollama_call_disables_thinking_for_complete_content(monkeypatch) -> None:
    captured = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps(
                {"message": {"content": "SELECT f.filer_id FROM filers AS f LIMIT 1"}}
            ).encode()

    def fake_urlopen(request, timeout):
        captured.update(json.loads(request.data.decode()))
        return FakeResponse()

    monkeypatch.setattr(ask_database, "OLLAMA_ENDPOINTS", ["http://local/api/chat"])
    monkeypatch.setattr(ask_database.urllib.request, "urlopen", fake_urlopen)
    status, _ = ask_database._call_messages(
        [{"role": "user", "content": "test"}], "qwen3.5:9b"
    )
    assert status == "ok"
    assert captured["think"] is False


def test_sql_validator_allows_curated_read_only_query() -> None:
    valid, message = ask_database._validate_sql(
        "SELECT f.filer_id, f.filer FROM filers AS f ORDER BY f.filer_id LIMIT 25"
    )
    assert valid is True
    assert message == "SQL passed validation."

    cte_valid, _ = ask_database._validate_sql(
        "WITH selected AS (SELECT f.filer_id AS id FROM filers AS f LIMIT 10) "
        "SELECT selected.id FROM selected LIMIT 10"
    )
    assert cte_valid is True


def test_sql_validator_rejects_and_locally_repairs_aggregate_grouping() -> None:
    sql = (
        "SELECT f.filer_id, f.filer, SUM(t.amount_num) AS total "
        "FROM transactions AS t JOIN filers AS f ON f.filer_id = t.filer_id "
        "GROUP BY f.filer_id, f.filer, SUM(t.amount_num) "
        "ORDER BY total DESC LIMIT 20"
    )

    valid, message = ask_database._validate_sql(sql)
    assert valid is False
    assert "Aggregate functions are not allowed" in message

    repaired = ask_database._known_error_repair(sql, message)
    assert repaired is not None
    assert "GROUP BY f.filer_id, f.filer ORDER BY" in repaired
    assert "SELECT f.filer_id, f.filer, SUM(t.amount_num)" in repaired
    assert ask_database._validate_sql(repaired)[0] is True


@pytest.mark.parametrize("bad_alias", ["c", "f"])
def test_known_repair_corrects_filer_committee_column_hallucinations(
    bad_alias,
) -> None:
    sql = (
        f"SELECT {bad_alias}.committee_id, {bad_alias}.committee_name, "
        "SUM(t.amount_num) AS total "
        "FROM transactions AS t JOIN filers AS f ON f.filer_id = t.filer_id "
        f"GROUP BY {bad_alias}.committee_id, {bad_alias}.committee_name "
        "ORDER BY total DESC LIMIT 20"
    )
    valid, message = ask_database._validate_sql(sql)
    assert valid is False

    repaired = ask_database._known_error_repair(sql, message)
    assert repaired is not None
    assert "f.filer_id" in repaired
    assert "f.filer" in repaired
    assert ask_database._validate_sql(repaired)[0] is True


def test_filer_name_results_require_and_locally_add_filer_id() -> None:
    sql = (
        "SELECT f.filer AS committee_name, SUM(t.amount_num) AS total "
        "FROM transactions AS t JOIN filers AS f ON f.filer_id = t.filer_id "
        "GROUP BY f.filer ORDER BY total DESC LIMIT 20"
    )
    valid, message = ask_database._validate_sql(sql)
    assert valid is False
    assert "must include filer_id" in message

    valid, _, repaired, changed = ask_database._validate_with_known_repairs(
        sql, allow_repair=True
    )
    assert valid is True
    assert changed is True
    assert "SELECT f.filer_id AS filer_id," in repaired
    assert "GROUP BY f.filer, f.filer_id" in repaired

    global_valid, _ = ask_database._validate_sql(
        "SELECT SUM(t.amount_num) AS statewide_total "
        "FROM transactions AS t LIMIT 1"
    )
    assert global_valid is True


def test_sql_validator_blocks_unsafe_or_unapproved_sql() -> None:
    cases = [
        "DELETE FROM filers LIMIT 1",
        "SELECT * FROM filers",
        "SELECT * FROM filers LIMIT 501",
        "SELECT * FROM sqlite_master LIMIT 10",
        "SELECT f.not_a_column FROM filers AS f LIMIT 10",
        "SELECT c.committee_id FROM filers AS f LIMIT 10",
        "SELECT randomblob(1000000) FROM filers LIMIT 1",
    ]
    for sql in cases:
        valid, _ = ask_database._validate_sql(sql)
        assert valid is False, sql


def test_manual_sql_runs_read_only_preview(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "ask.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "CREATE TABLE filers (filer_id TEXT, filer TEXT, filer_norm TEXT, transaction_count INTEGER, first_tran_date TEXT, last_tran_date TEXT, total_money_in REAL, total_money_out REAL)"
        )
        conn.executemany(
            "INSERT INTO filers VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("1", "Committee One", "committee one", 4, "2024-01-01", "2026-01-01", 1000, 500),
                ("2", "Committee Two", "committee two", 2, "2025-01-01", "2026-01-01", 500, 100),
            ],
        )
    monkeypatch.setattr(cfor.common, "DB_PATH", db_path)
    headers, rows = ask_database._validated_run(
        "Manual SQL",
        "SELECT f.filer_id, f.filer FROM filers AS f ORDER BY f.filer_id LIMIT 10",
        "unused",
        False,
    )
    assert headers == ["generated_sql", "sql_status", "filer_id", "filer"]
    assert rows[0][1] == "validated"
    assert rows[0][2:] == ("1", "Committee One")
    assert rows[1][0:2] == ("", "")

    blocked_headers, blocked_rows = ask_database._validated_run(
        "Manual SQL",
        "SELECT f.filer_id, s.name FROM filers AS f, sqlite_master AS s LIMIT 1",
        "unused",
        False,
    )
    assert blocked_headers == ask_database.HEADERS
    assert blocked_rows[0][1] == "validation_error"


def test_generated_query_uses_local_repair_before_model_retry(
    tmp_path, monkeypatch
) -> None:
    db_path = tmp_path / "aggregate-repair.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "CREATE TABLE filers (filer_id TEXT, filer TEXT, filer_norm TEXT, "
            "transaction_count INTEGER, first_tran_date TEXT, last_tran_date TEXT, "
            "total_money_in REAL, total_money_out REAL)"
        )
        conn.execute(
            "CREATE TABLE transactions (filer_id TEXT, tran_date_iso TEXT, "
            "transaction_direction TEXT, amount_num REAL)"
        )
        conn.executemany(
            "INSERT INTO filers VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("1", "Committee One", "committee one", 2, "2025-01-01", "2025-02-01", 300, 0),
                ("2", "Committee Two", "committee two", 1, "2025-03-01", "2025-03-01", 50, 0),
            ],
        )
        conn.executemany(
            "INSERT INTO transactions VALUES (?, ?, ?, ?)",
            [
                ("1", "2025-01-01", "money_in", 100),
                ("1", "2025-02-01", "money_in", 200),
                ("2", "2025-03-01", "money_in", 50),
            ],
        )

    monkeypatch.setattr(cfor.common, "DB_PATH", db_path)

    def unexpected_model_repair(*args):
        pytest.fail("The known SQL error should be repaired locally.")

    monkeypatch.setattr(ask_database, "_repair", unexpected_model_repair)
    bad_sql = (
        "SELECT f.filer AS committee_name, "
        "SUM(t.amount_num) AS total_contributions_2025 "
        "FROM transactions AS t JOIN filers AS f ON t.filer_id = f.filer_id "
        "WHERE strftime('%Y', t.tran_date_iso) = '2025' "
        "AND t.transaction_direction = 'money_in' "
        "GROUP BY f.filer, SUM(t.amount_num) "
        "ORDER BY total_contributions_2025 DESC LIMIT 20"
    )
    monkeypatch.setattr(ask_database, "_generate", lambda question, model: ("ok", bad_sql))
    ask_database._LAST_KEY = None
    ask_database._LAST_HEADERS = None
    ask_database._LAST_ROWS = None
    form = {
        "sql_mode": "generate",
        "question": "What were the top committees?",
        "model": "unused",
    }
    headers, rows = ask_database.run(form)

    assert headers == [
        "generated_sql", "sql_status", "filer_id", "committee_name",
        "total_contributions_2025",
    ]
    assert rows[0][1] == "validated_repaired"
    assert rows[0][2:] == ("1", "Committee One", 300.0)
    assert rows[1][2:] == ("2", "Committee Two", 50.0)
    assert "GROUP BY f.filer, f.filer_id" in rows[0][0]
    assert ask_database.export_headers(form) == [
        "filer_id", "committee_name", "total_contributions_2025"
    ]
    assert list(ask_database.export_rows(form))[0] == (
        "1", "Committee One", 300.0
    )
