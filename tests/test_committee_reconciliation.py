import csv
import io
import sqlite3

import pytest

import cfor.common
from cfor.investigation_schema import create_investigation_tables
from cfor.queries import committee_reconciliation as module
from test_investigation_patterns import COLUMNS_SQL, _insert


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "reconciliation.db"
    with sqlite3.connect(path) as conn:
        conn.execute(COLUMNS_SQL)
        conn.execute("CREATE TABLE filers (filer_id TEXT PRIMARY KEY)")
        conn.executemany("INSERT INTO filers VALUES (?)", [(str(i),) for i in range(1, 6)])
    monkeypatch.setattr(cfor.common, "DB_PATH", path)
    return path


def populate(path, reports):
    with sqlite3.connect(path) as conn:
        for i, item in enumerate(reports, 1):
            # id, date, sender, recipient, amount, role, optional status/original
            tid, day, sender, recipient, amount, role, *extra = item
            filer, other = (sender, recipient) if role == "source" else (recipient, sender)
            _insert(conn, i, tid, extra[1] if len(extra) > 1 else tid,
                    day, filer, f"Committee {filer}", other, f"Committee {other}",
                    amount, "money_out" if role == "source" else "money_in", "Tester",
                    status=extra[0] if extra else "Original")
        create_investigation_tables(conn)


def query(**options):
    form = {"start_date": "2025-01-01", "end_date": "2025-01-31", **options}
    return [dict(zip(module.HEADERS, r)) for r in module.run(form)[1]]


def test_exact_pair_and_symmetric_missing_reports(db):
    populate(db, [
        ("1", "2025-01-03", "1", "2", 1000, "source"),
        ("2", "2025-01-03", "1", "2", 1000, "target"),
        ("3", "2025-01-04", "1", "2", 900, "source"),
        ("4", "2025-01-04", "1", "2", 800, "target"),
        ("5", "2025-01-04", "2", "1", 900, "target"),
    ])
    rows = query()
    assert len(rows) == 4
    pair = rows[0]
    assert pair["match_status"] == module.STATUSES["matched"]
    assert (pair["expenditure_transaction_id"], pair["contribution_transaction_id"]) == ("1", "2")
    assert pair["expenditure_amount"] == pair["contribution_amount"] == "1000.00"
    assert all(r["match_status"] == module.STATUSES["unmatched"] for r in rows[1:])
    assert len(query(match_status="unmatched", max_rows="1")) == 1
    assert query(committee_id="2") == rows
    assert query(committee_id="5") == []


def test_date_boundaries_and_reverse_competitor(db):
    populate(db, [
        ("1", "2025-01-31", "1", "2", 1000, "source"),
        ("2", "2025-02-03", "1", "2", 1000, "target"),
        ("3", "2024-12-31", "1", "2", 200, "source"),
        ("4", "2025-01-01", "1", "2", 200, "target"),
        ("5", "2025-01-31", "1", "2", 300, "source"),
        ("6", "2025-02-07", "1", "2", 300, "target"),
        ("7", "2025-02-14", "1", "2", 300, "source"),
    ])
    rows = query()
    assert len(rows) == 3
    assert sum(r["match_status"] == module.STATUSES["possible"] for r in rows) == 2
    assert all("outside the selected" in r["explanation"] for r in rows[:2])
    assert rows[2]["match_status"] == module.STATUSES["ambiguous"]
    assert rows[2]["candidate_count"] == 1  # Opposite side has two choices.
    assert all(r["match_status"] == module.STATUSES["unmatched"] for r in query(date_tolerance="0"))


def test_duplicate_reports_never_reuse_counterpart(db):
    populate(db, [
        ("1", "2025-01-01", "1", "2", 100, "source"),
        ("2", "2025-01-01", "1", "2", 100, "source"),
        ("3", "2025-01-01", "1", "2", 100, "target"),
    ])
    rows = query(max_rows="1")
    assert rows[0]["match_status"] == module.STATUSES["ambiguous"]
    assert rows[0]["contribution_transaction_id"] == ""
    rows = query()
    assert len(rows) == 3
    assert rows[-1]["candidate_transaction_ids"] == "1, 2"


def test_current_versions_deletion_and_unknown_committee(db):
    populate(db, [
        ("1", "2025-01-01", "1", "2", 100, "source"),
        ("2", "2025-01-01", "1", "2", 150, "source", "Amended", "1"),
        ("3", "2025-01-01", "1", "2", 150, "target"),
        ("4", "2025-01-02", "1", "2", 200, "source"),
        ("5", "2025-01-02", "1", "2", 200, "source", "Deleted", "4"),
        ("6", "2025-01-03", "1", "99", 300, "source"),
    ])
    rows = query()
    assert len(rows) == 2
    assert rows[0]["expenditure_transaction_id"] == "2"
    assert rows[0]["match_status"] == module.STATUSES["matched"]
    assert rows[1]["match_status"] == module.STATUSES["cannot_evaluate"]


def test_modern_analysis_scope_and_cash_only(db):
    populate(db, [
        ("1", "2025-01-01", "1", "2", 100, "source"),
        ("2", "2025-01-01", "1", "2", 100, "target"),
        ("3", "2025-01-02", "1", "2", 200, "target"),
    ])
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE transactions SET SUBTYPE = 'In-Kind Contribution' WHERE TRAN_ID = '3'")
        # The modern analysis view excludes non-complete records before ledger construction.
        conn.execute("CREATE VIEW v_transactions_analysis AS SELECT * FROM transactions WHERE TRAN_ID <> '1'")
        create_investigation_tables(conn)
    rows = query()
    assert len(rows) == 1
    assert rows[0]["contribution_transaction_id"] == "2"
    assert rows[0]["match_status"] == module.STATUSES["unmatched"]


@pytest.mark.parametrize("options", [
    {"start_date": ""}, {"end_date": "2024-01-01"}, {"start_date": "2025-02-30"},
    {"date_tolerance": "-1"}, {"date_tolerance": "31"}, {"date_tolerance": "abc"},
    {"committee_id": "1 OR 1=1"}, {"committee_id": "1,2"},
    {"max_rows": "0"}, {"max_rows": "100001"}, {"match_status": "bogus"},
])
def test_invalid_options(options):
    with pytest.raises(ValueError):
        query(**options)


def test_web_preview_export_and_help(db):
    populate(db, [
        ("1", "2025-01-01", "1", "2", 1000, "source"),
        ("2", "2025-01-01", "1", "2", 1000, "target"),
    ])
    from cfor.web import app
    client = app.test_client()
    page = client.get("/query/committee_reconciliation")
    assert page.status_code == 200
    assert b"How it works" in page.data
    form = {"qkey": "committee_reconciliation", "start_date": "2025-01-01", "end_date": "2025-01-31"}
    preview = client.post("/query/committee_reconciliation", data=form)
    assert b"Preview contains <b>1</b> row " in preview.data
    assert b"Both sides found (same date)" in preview.data
    exported = client.post("/export", data=form)
    assert exported.status_code == 200
    rows = list(csv.DictReader(io.StringIO(exported.get_data(as_text=True).lstrip("\ufeff"))))
    assert len(rows) == 1
    assert rows[0]["expenditure_transaction_id"] == "1"
    assert rows[0]["contribution_transaction_id"] == "2"
