import sqlite3
import json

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


def test_sql_validator_blocks_unsafe_or_unapproved_sql() -> None:
    cases = [
        "DELETE FROM filers LIMIT 1",
        "SELECT * FROM filers",
        "SELECT * FROM filers LIMIT 501",
        "SELECT * FROM sqlite_master LIMIT 10",
        "SELECT f.not_a_column FROM filers AS f LIMIT 10",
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
    assert blocked_rows[0][1] == "sql_error"
