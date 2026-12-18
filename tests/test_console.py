"""Integration checks for the research console with isolated campaign and review files."""

import csv
import io
import json
import sqlite3
from contextlib import closing

import pytest

from cfor import common, review_store, web
from cfor.directory import ICONS
from cfor.queries import ask_database


@pytest.fixture
def client(tmp_path, monkeypatch):
    path = tmp_path / "campaign.db"
    monkeypatch.setattr(common, "DB_PATH", path)
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(tmp_path / "reviews.db"))
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript("""
            CREATE TABLE transactions_all(tran_date_iso TEXT, visible INTEGER);
            CREATE INDEX dates ON transactions_all(tran_date_iso);
            CREATE VIEW transactions AS SELECT * FROM transactions_all WHERE visible = 1;
            CREATE VIEW transactions_non_deleted AS SELECT * FROM transactions_all WHERE visible >= 0;
            INSERT INTO transactions_all VALUES
            (NULL, 1), ('2000-01-01', -1), ('2025-02-05', 1), ('2025-02-06', 1), ('2026-03-01', 0);
            CREATE TABLE filers (
                filer_id TEXT, filer TEXT, filer_norm TEXT, transaction_count INTEGER,
                first_tran_date TEXT, last_tran_date TEXT, total_money_in REAL, total_money_out REAL
            );
            INSERT INTO filers VALUES
            ('1','School A','school a',3,'2025-02-05','2025-02-06',0,20),
            ('2','School B','school b',2,'2025-02-05','2025-02-06',20,0),
            ('3','School C','school c',1,'2025-02-05','2025-02-06',10,0);
        """)
    web.ensure_registry()
    return web.app.test_client()


def test_coverage_and_scopes_are_cached_until_database_changes(client, monkeypatch):
    from cfor import db_statistics as statistics

    statements = []

    def tracked_connection():
        conn = common.connect_ro()
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(statistics, "connect_ro", tracked_connection)
    assert b"2025-02-05 through 2025-02-06" in client.get("/").data
    assert not any("COUNT(*) FROM transactions" in sql for sql in statements)
    assert b"Database Statistics" in client.get("/statistics").data
    assert statistics.statistics(detailed=True)["counts"] == {
        "transactions": 3, "transactions_non_deleted": 4, "transactions_all": 5,
        "filers": 3, "filer_ids": 3,
    }
    statements.clear()
    assert client.get("/").status_code == client.get("/statistics").status_code == 200
    assert not statements
    with closing(sqlite3.connect(common.DB_PATH)) as conn:
        conn.executescript("INSERT INTO transactions_all VALUES ('2025-03-06',1);")
    assert b"2025-02-05 through 2025-03-06" in client.get("/").data
    assert statistics.statistics(detailed=True)["counts"]["transactions"] == 4


def test_directory_is_usable_without_data_and_scans_plugins_once(client, monkeypatch, tmp_path):
    monkeypatch.setattr(common, "DB_PATH", tmp_path / "missing.db")
    monkeypatch.setattr(web.app, "debug", False)
    monkeypatch.setattr(web, "plugin_fingerprint", lambda: pytest.fail("Unexpected scan"))
    response = client.get("/")
    assert b"could not be opened" in response.data
    assert client.get("/statistics").status_code == 200
    assert set(ICONS) == set(web.REGISTRY)
    for key in web.REGISTRY:
        assert response.data.count(f'href="/query/{key}"'.encode()) == 1
    assert not common.DB_PATH.exists()


def test_preview_limit_is_independent_from_export_and_no_global_row_cache(client):
    form = {"qkey": "filer_lookup", "filer_name": "school", "max_rows": "2", "_limit": "1"}
    page = client.post("/query/filer_lookup", data=form)
    assert b"School A" in page.data and b"School B" not in page.data
    assert b"More rows available in CSV" in page.data
    with client.post("/export", data=form) as response:
        rows = list(csv.reader(io.StringIO(response.get_data(as_text=True))))
    assert [row[1] for row in rows] == ["filer", "School A", "School B"]
    assert not hasattr(web, "LAST_RESULT")
    for value, limit in [("no", "500"), ("0", "1"), ("999999", "10000")]:
        page = client.post("/query/filer_lookup", data={**form, "_limit": value})
        assert f'name="_limit" value="{limit}"'.encode() in page.data


def test_csv_closes_early_disconnect_and_preserves_quoted_fields(client, monkeypatch):
    module = web.REGISTRY["filer_lookup"]
    closed = []
    def export_rows(form):
        try:
            for i in range(10000):
                yield str(i), 'text, "value"\nwith newline'
        finally:
            closed.append(i)

    monkeypatch.setattr(module, "export_rows", export_rows)
    with client.post("/export", data={"qkey": "filer_lookup"}, buffered=False) as response:
        chunk = next(response.response)
        assert len(chunk) >= 65536
        assert b'"text, ""value""\nwith newline"\r\n' in chunk
    assert len(closed) == 1 and closed[0] < 9999


def test_query_and_lazy_export_errors_are_visible_without_tracebacks(client):
    form = {"qkey": "committee_reconciliation", "start_date": "", "end_date": ""}
    preview = client.post("/query/committee_reconciliation", data=form)
    exported = client.post("/export", data=form)
    assert exported.status_code == 400 and exported.mimetype == "text/html"
    for response in (preview, exported):
        assert b"Enter valid start and end dates." in response.data
        assert b"Traceback" not in response.data


def test_ask_export_uses_displayed_sql_and_validation_with_no_second_generation(client, monkeypatch):
    calls = []
    sql = "SELECT t.tran_date_iso FROM transactions AS t ORDER BY t.tran_date_iso LIMIT 10"

    def generate(*args):
        calls.append(args)
        return "ok", sql

    monkeypatch.setattr(ask_database, "_generate", generate)
    form = {"qkey": "ask_database", "sql_mode": "generate", "question": "Show dates", "model": "test"}
    preview = client.post("/query/ask_database", data=form)
    assert f'name="manual_sql" value="{sql}"'.encode() in preview.data
    manual = {"qkey": "ask_database", "sql_mode": "manual", "manual_sql": sql}
    data = client.post("/export", data=manual).data
    assert b"2025-02-06" in data and b"generated_sql" not in data
    assert len(calls) == 1
    assert b"validation_error" in client.post("/export", data={**manual, "manual_sql": "DELETE FROM filers"}).data
    assert client.post("/export", data=form).data == data
    assert len(calls) == 2  # One model call for the whole new export, including headers.
    manual["manual_sql"] = "SELECT t.tran_date_iso FROM transactions AS t WHERE t.tran_date_iso > '2030' LIMIT 1"
    assert client.post("/export", data=manual).data == b"tran_date_iso\r\n"
    assert b"Preview contains <b>0</b> rows" in client.post("/query/ask_database", data=manual).data


def test_prefix_applies_to_assets_forms_and_investigation_links(client):
    prefix = {"SCRIPT_NAME": "/cfor"}
    page = client.get("/query/transactions_search", environ_overrides=prefix)
    for path in ("static/icons.svg", "static/console.css", "static/query.js",
                 "query/transactions_search", "export", "investigations", "statistics"):
        assert f'"/cfor/{path}'.encode() in page.data
    payload = {"pattern_type": "Test", "committee_ids": "1"}
    with web.app.test_request_context("/", environ_overrides=prefix):
        finding_id, markup = review_store.review_action_html("investigation_patterns", payload)
        assert 'action="/cfor/reviews/save"' in markup
    saved = client.post("/reviews/save", environ_overrides=prefix, data={
        "finding_id": finding_id, "source_module": "investigation_patterns",
        "finding_json": json.dumps(payload), "investigation_name": "Study <A>",
    })
    url = saved.location.split("?")[0]
    assert url.startswith("/cfor/investigations/")
    results = client.get("/query/saved_findings", environ_overrides=prefix)
    assert f'href="{url}"'.encode() in results.data
    assert b"Study &lt;A&gt;" in results.data
    with client.post("/export", data={"qkey": "saved_findings"}) as response:
        assert b"Study <A>" in response.data and b"<a class=" not in response.data
