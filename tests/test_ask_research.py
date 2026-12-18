"""Offline regressions for the Research, generated and manual Ask paths."""
import csv
import io
import json
from pathlib import Path
import re
import sqlite3
import sys
import threading
from unittest.mock import Mock, patch

import pytest

import cfor.common
from cfor.queries import _ask_runs as runs, ask_database as ask
from cfor.queries._ask_plan import EXAMPLES
with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1]), *sys.path]):
    from scripts.benchmark_ask import CASES, check, fixture


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "research.db"
    fixture(path)
    monkeypatch.setattr(cfor.common, "DB_PATH", path)
    monkeypatch.setattr(ask, "OLLAMA_MODEL", "offline")
    monkeypatch.setattr(ask, "_call_messages", Mock(side_effect=AssertionError("Unexpected model call")))
    return path


@pytest.mark.parametrize("case", CASES, ids=lambda case: case[0])
def test_reference_answers(db, case):
    check(case)


@pytest.mark.parametrize("example", EXAMPLES)
def test_every_suggestion_uses_local_queries(db, example):
    ask.run({"example": example, "question": "Ignored"})


def test_scopes_and_boundary_records(db):
    _, rows = ask.run({"question": "Cash contributions to filer 2 in 2025", "record_scope": "non_deleted"})
    assert rows[0][2] == 520
    _, versions = ask.run({"question": "Compare amendments for filer 1 in 2025", "record_scope": "all"})
    assert [(row[3], row[4], row[-1]) for row in versions] == [("14", "Deleted", None), ("12", "Amended", -200)]
    _, rows = ask.run({"question": "Cash contributions to filer 1 from 2025-01-01 through 2025-12-31"})
    assert rows[0][2] == 30.19
    with pytest.raises(ValueError, match="duplicate dollars"):
        ask.run({"question": "Contributions to filer 2", "record_scope": "all"})
    with pytest.raises(ValueError, match="Complete"):
        ask.run({"question": "Transfers between committee 2 and PAC 3", "record_scope": "non_deleted"})


def test_ledger_repetition_competition_and_direction(db):
    headers, rows = ask.run({"question": "Transfers between PAC 1 and PAC 2"})
    assert len(rows) == 2
    assert {row[headers.index("match_status")] for row in rows} == {"combined", "matched"}
    assert {row[headers.index("evidence_ids")] for row in rows} == {"A,B,C", "D,E"}
    _, rivals = ask.run({"question": "What moved from PAC 3 to PAC 1?"})
    assert len(rivals) == 3
    assert {row[headers.index("match_status")] for row in rivals} == {"ambiguous"}
    _, rows = ask.run({"question": "How much did PAC 3 pay to PAC 1?"})
    assert rows[0][2:4] == (18, 2)
    _, rows = ask.run({"question": "Which committees received money from PAC 2?"})
    assert [(r[0], r[2]) for r in rows] == [("1", 50), ("3", 20)]
    with pytest.raises(ValueError, match="which committee"):
        ask.run({"question": "Transfers for PAC 1 and PAC 2"})


def test_movement_needs_a_report_in_the_selected_interval(db):
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE committee_money_edges SET transaction_date='2026-01-03' WHERE transaction_id='G'")
    assert not ask.run({"question": "Transfers between PAC 2 and PAC 3 on 2026-01-02"})[1]
    assert len(ask.run({"question": "Transfers between PAC 2 and PAC 3 on 2026-01-03"})[1]) == 1


@pytest.mark.parametrize("question,sql", [
    ("Top 2 donors", "SELECT contributor_payee, amount_num FROM transactions ORDER BY amount_num LIMIT 2"),
    ("Waived penalties", "SELECT * FROM campaign_finance_penalties WHERE status = 'waived' LIMIT 5"),
    ("Cash expenditures", "SELECT amount_num FROM transactions LIMIT 2"),
    ("What happened?", "SELECT amount_num FROM transactions WHERE CAST(tran_date_iso AS INTEGER)>20240101 LIMIT 1"),
])
def test_live_model_regressions(question, sql):
    with pytest.raises(ValueError):
        ask._check_generated(question, sql)


def test_research_browser_csv_and_context_isolation(db, monkeypatch, web):
    web.ensure_registry()
    client = web.app.test_client()
    other = web.app.test_client()
    page = client.get("/query/ask_database")
    assert b'value="research" checked' in page.data
    form = {"question": "Top 2 committees by contributions in 2025", "_limit": "1"}
    page = client.post("/query/ask_database", data=form)
    assert b"Export this answer" in page.data
    token = re.search(rb'name="run_id" value="([^"]+)"', page.data)[1].decode()
    assert f'name="context" value="{token}"'.encode() in page.data
    export = {"run_id": token, "qkey": "ask_database"}
    first = client.post("/export", data=export)
    assert first.mimetype == "text/csv"
    assert list(csv.reader(io.StringIO(first.get_data(as_text=True)))) == [
        ["filer_id", "filer", "total_amount", "report_count", "known_amounts", "sample_report_id"],
        ["2", "Beta", "70.0", "2", "2", "4"], ["1", "Alpha PAC", "30.19", "2", "2", "1"]]
    assert other.post("/export", data=export).status_code == 400
    continued = {"context": token, "continue": "1", "question": "Which of those had penalties?"}
    result = client.post("/query/ask_database", data=continued)
    assert b"Case Closed - No Violation" in result.data
    assert b"Payment Received" not in result.data
    assert b"no longer available" in other.post("/query/ask_database", data=continued).data
    another = {**continued, "question": "Which of those received money from other committees?"}
    selected = client.post("/query/ask_database", data=another)
    assert b"<td>2000.0</td>" in selected.data and b"<td>59.0</td>" in selected.data
    reset = client.post("/query/ask_database", data={"question": "Which of those had penalties?"})
    assert b"Continue a prior" in reset.data
    assert client.post("/export", data=export).data == first.data
    monkeypatch.setattr(runs, "TTL", -1)
    assert client.post("/export", data=export).status_code == 400


def test_followup_keeps_period_and_changes_filter_without_reordering_pair(db, web):
    with web.app.test_client() as client:
        assert client.get("/query/ask_database").status_code == 200
        form = {"question": "How much did PAC 2 receive from PAC 1 in 2025?"}
        ask.run(form)
        _, rows = ask.run({"context": form["_ask_run"], "continue": "1", "question": "What about 2025?"})
        assert rows[0][0:3] == ("2", "Beta", 2000.0)


def test_answer_expires_after_database_update(db, web):
    with web.app.test_client() as client:
        assert client.get("/query/ask_database").status_code == 200
        form = {"question": "Contribution totals in 2025"}
        ask.run(form)
        with db.open("ab") as output:
            output.write(b"\x00")
        with pytest.raises(ValueError, match="no longer"):
            ask.export_rows({"run_id": form["_ask_run"]})


def test_qwen_topic_shape_and_application_owned_ids(db, monkeypatch):
    payloads = []
    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps({"message": {"content": json.dumps({"topic": "totals"})}}).encode()

    def chat(request, timeout):
        payloads.append(json.loads(request.data))
        return Reply()

    monkeypatch.setattr(ask, "OLLAMA_ENDPOINTS", ["http://fixture.invalid/api/chat"])
    monkeypatch.setattr(ask.urllib.request, "urlopen", chat)
    # Restore only the transport, keeping the fake urllib endpoint.
    monkeypatch.setattr(ask, "_call_messages", _TRANSPORT)
    _, rows = ask.run({"question": "Show funds for filer 2 in 2025"})
    assert rows[0][:3] == ("2", "Beta", 170)
    payload, = payloads
    assert payload["format"]["additionalProperties"] is False
    assert payload["options"]["num_predict"] == 80
    assert payload["options"]["temperature"] == 0 and payload["think"] is False
    assert len(payload["messages"][0]["content"]) < 1500
    assert "transactions_all" not in str(payload)
    mock = Mock(return_value=("ok", '{"topic":"totals","ids":["3"]}'))
    monkeypatch.setattr(ask, "_call_messages", mock)
    with pytest.raises(ValueError, match="supported topic"):
        ask.run({"question": "Show funds for filer 2 in 2025"})


_TRANSPORT = ask._call_messages


@pytest.mark.parametrize("sql", [
    "WITH t AS (SELECT filer_id FROM filers LIMIT 1) SELECT * FROM t",
    "SELECT filer_id FROM filers LIMIT 1,100000",
    "SELECT filer_id FROM filers LIMIT 1+900",
    "SELECT filer_id FROM filers WHERE filer='LIMIT 1'",
    "SELECT filer_id FROM filers -- LIMIT 1",
    "SELECT filer_id FROM filers LIMIT 501 OFFSET 1",
])
def test_requires_outer_limit(sql):
    assert not ask._validate_sql(sql)[0]


def test_column_authorization_view_dependencies_and_scopes(db):
    sql = "SELECT COUNT(*) FROM transactions LIMIT 1"
    assert ask._run_sql(sql, "default")[1] == [(10,)]
    assert ask._run_sql("SELECT amount_num FROM transactions ORDER BY amount_num DESC LIMIT 1 OFFSET 1")[1] == [(1000,)]
    for sql in ("SELECT private_note FROM transactions LIMIT 1",
                "SELECT * FROM transactions LIMIT 1",
                "SELECT private_note FROM transactions_all LIMIT 1",
                "SELECT t.amount_num FROM transactions t, transactions_all u LIMIT 1"):
        with pytest.raises((sqlite3.Error, ValueError), match="authorized|prohibited|Unsupported source"):
            ask._run_sql(sql, "default")
    assert ask._run_sql("SELECT COUNT(*) FROM transactions_all LIMIT 1")[1] == [(14,)]


def test_generated_drafts_are_compiled_and_repaired_once(db, monkeypatch):
    wrong = "SELECT COUNT(*) FROM transactions_all LIMIT 1"
    right = "SELECT COUNT(*) FROM transactions LIMIT 1"
    monkeypatch.setattr(ask, "_generate", Mock(return_value=("ok", wrong)))
    repair = Mock(return_value=("ok", right))
    monkeypatch.setattr(ask, "_repair", repair)
    form = {"sql_mode": "generate", "question": "How many transactions?"}
    _, rows = ask.run(form)
    assert rows[0] == (right, "validated_repaired", 10)
    repair.assert_called_once()
    repair.reset_mock()
    repair.return_value = ("ok", "SELECT not_a_column FROM transactions LIMIT 1")
    _, rows = ask.run({**form, "generate_only": "on"})
    assert "error" in rows[0][1]
    repair.assert_called_once()
    _, rows = ask.run({"sql_mode": "manual", "manual_sql": right, "generate_only": "on"})
    assert rows[0][1] == "validated_draft"


@pytest.mark.parametrize(("question", "predicate"), [
    ("Cash contributions in 2025", "subtype = 'Cash Contribution'"),
    ("In-kind contributions in 2025", "subtype = 'In-Kind Contribution'"),
    ("All contributions in 2025", "subtype IN ('Cash Contribution', 'In-Kind Contribution')"),
    ("Gross receipts in 2025", "transaction_direction = 'money_in'"),
])
def test_generated_money_filters(db, question, predicate):
    sql = "SELECT SUM(amount_num) FROM transactions WHERE {} AND tran_date_iso BETWEEN '2025-01-01' AND '2025-12-31' LIMIT 1"
    ask._check_generated(question, sql.format(predicate))
    for invalid in ("transaction_direction = 'money_in'", "subtype IN ('Cash Contribution', 'In-Kind Contribution')",
                    "subtype = 'Cash Contribution'", "subtype = 'In-Kind Contribution'"):
        if invalid != predicate:
            with pytest.raises(ValueError):
                ask._check_generated(question, sql.format(invalid))


def test_generated_sql_needs_requested_subject_period_and_rank():
    question = "Top 3 payees for filer 42 in 2025"
    sql = ("SELECT contributor_payee, SUM(amount_num) FROM transactions "
           "WHERE filer_id = '42' AND tran_date_iso BETWEEN '2025-01-01' AND '2025-12-31' "
           "GROUP BY contributor_payee ORDER BY SUM(amount_num) DESC LIMIT 3")
    ask._check_generated(question, sql)
    for wrong in (sql.replace("42", "142"), sql.replace("2025", "2024"), sql.replace("LIMIT 3", "LIMIT 8")):
        with pytest.raises(ValueError):
            ask._check_generated(question, wrong)


def test_shared_deadline_result_size_and_duplicate_filer_guard(db, monkeypatch):
    with pytest.raises(ValueError, match="multiple names"):
        ask._run_sql("SELECT SUM(t.amount_num) FROM transactions t JOIN filers f ON t.filer_id = f.filer_id LIMIT 1", "default")
    monkeypatch.setattr(runs, "MAX_BYTES", 1)
    with pytest.raises(ValueError, match="too large"):
        ask._run_sql("SELECT filer_id FROM filers LIMIT 1")
    monkeypatch.setattr(runs, "TIMEOUT", -1)
    with pytest.raises(ValueError, match="timed out"):
        ask.run({"question": "Totals for filer 1"})


def test_cancel_interrupts_model_wait_and_checks_owner(db, monkeypatch, web):
    entered, finish = threading.Event(), threading.Event()
    client = web.app.test_client()
    other = web.app.test_client()
    assert client.get("/query/ask_database").status_code == 200

    def stall(*args, **kwargs):
        entered.set()
        finish.wait(4)
        raise TimeoutError("fixture")

    monkeypatch.setattr(ask, "_call_messages", _TRANSPORT)
    monkeypatch.setattr(ask.urllib.request, "urlopen", stall)
    monkeypatch.setattr(ask, "OLLAMA_ENDPOINTS", ["http://fixture.invalid/api/chat"])
    result = []

    def submit():
        result.append(client.post("/query/ask_database", data={
            "job": "abc", "question": "Show funds for filer 1",
        }))

    worker = threading.Thread(target=submit)
    worker.start()
    try:
        assert entered.wait(2)
        assert not other.post("/ask/cancel", data={"job": "abc"}).json["cancelled"]
        assert client.post("/ask/cancel", data={"job": "abc"}).json["cancelled"]
        worker.join(2)
        response, = result
        assert response.status_code == 200
        assert b"Search cancelled. No answer was saved." in response.data
    finally:
        finish.set()
        worker.join(2)
