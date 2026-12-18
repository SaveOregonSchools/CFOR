import csv
import io
import json
import sqlite3

import cfor.common
from cfor.investigation_dashboard import (
    build_case_data,
    evidence_csv,
    generate_ai_brief,
)

from cfor.review_store import (
    excluded_finding_ids,
    feedback_summary,
    findings_for_investigation,
    get_investigation,
    list_investigations,
    save_finding_review,
    stable_finding_id,
    update_finding_review,
    update_investigation,
)


def test_case_review_feedback_and_exclusion_workflow(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(tmp_path / "reviews.db"))
    monkeypatch.setattr(cfor.common, "DB_PATH", tmp_path / "unavailable.db")
    payload = {
        "pattern_type": "Return flow",
        "first_date": "2026-01-01",
        "last_date": "2026-02-01",
        "committee_ids": "1, 2",
        "transaction_ids": "100, 101",
        "explanation": "A recorded transfer and later return transfer.",
        "interest_score": 88,
    }
    finding_id = stable_finding_id("investigation_patterns", payload)
    save_finding_review(
        finding_id=finding_id,
        source_module="investigation_patterns",
        finding_json=json.dumps(payload),
        investigation_name="Example case",
        review_label="follow_up",
        notes="Check filings.",
    )

    cases = list_investigations()
    assert len(cases) == 1
    assert cases[0]["finding_count"] == 1
    key = cases[0]["investigation_key"]
    assert findings_for_investigation(key)[0]["interest_score"] == 88

    update_finding_review(
        finding_id,
        investigation_name="Example case",
        review_label="false_positive",
        notes="Matching reports represented one transfer.",
        excluded=True,
        exclusion_reason="Duplicate presentation.",
    )
    assert excluded_finding_ids([finding_id]) == {finding_id}
    assert feedback_summary()[0]["false_positive_pct"] == 100.0

    import cfor.queries.ask_database as ask_database

    monkeypatch.setattr(ask_database, "OLLAMA_MODEL", "local-test-model")
    monkeypatch.setattr(
        ask_database,
        "_call_messages",
        lambda messages, model: ("ok", "Observed facts only."),
    )
    summary, model = generate_ai_brief(finding_id)
    assert model == "local-test-model"
    assert summary.endswith("Observed facts only.")
    assert "Unavailable transaction IDs include 100, 101" in summary
    finding = findings_for_investigation(key)[0]
    assert finding["ai_summary"] == summary

    new_key = update_investigation(
        key, name="Renamed case", summary="Updated scope", status="paused"
    )
    assert get_investigation(new_key)["status"] == "paused"
    assert findings_for_investigation(new_key)[0]["investigation_name"] == "Renamed case"


def test_case_data_timeline_network_and_safe_csv(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(tmp_path / "reviews.db"))
    db_path = tmp_path / "main.db"
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE transactions (
                TRAN_ID TEXT, tran_date_iso TEXT, filed_date_iso TEXT,
                due_date_iso TEXT, FILER_ID TEXT, FILER TEXT,
                CONTRIBUTOR_PAYEE_COMMITTEE_ID TEXT, CONTRIBUTOR_PAYEE TEXT,
                transaction_direction TEXT, amount_num REAL, SUBTYPE TEXT,
                TRAN_STATUS TEXT, ORIGINAL_ID TEXT, ATTEST_BY_NAME TEXT,
                FILED_BY_NAME TEXT
            );
            CREATE TABLE filers (filer_id TEXT, filer TEXT);
            CREATE TABLE campaign_finance_penalties (
                case_number TEXT, filer_id TEXT, filer_name TEXT, violation TEXT,
                penalty_amount REAL, status TEXT, final_order_date TEXT,
                violation_month TEXT, violation_year INTEGER
            );
            """
        )
        conn.execute(
            "INSERT INTO transactions VALUES "
            "('700', '2026-01-10', '2026-01-11', '2026-01-12', '1', "
            "'Committee A', '2', 'Committee B', 'money_out', 1200, "
            "'Cash Expenditure', 'Original', '700', 'Person', 'Person')"
        )
        conn.executemany(
            "INSERT INTO filers VALUES (?, ?)",
            [("1", "Committee A"), ("2", "Committee B")],
        )
        conn.execute(
            "INSERT INTO campaign_finance_penalties VALUES "
            "('P-1', '2', 'Committee B', '=Formula-like text', 100, 'Paid', "
            "'2026-02-01', 'January', 2026)"
        )
    monkeypatch.setattr(cfor.common, "DB_PATH", db_path)
    payload = {
        "pattern_type": "Transfer review", "first_date": "2026-01-10",
        "last_date": "2026-01-10", "committee_ids": "1, 2",
        "transaction_ids": "700", "explanation": "Review the transfer.",
        "interest_score": 70,
    }
    finding_id = stable_finding_id("coordination_patterns", payload)
    save_finding_review(
        finding_id=finding_id, source_module="coordination_patterns",
        finding_json=json.dumps(payload), investigation_name="Evidence case",
        review_label="interesting", notes="",
    )
    key = list_investigations()[0]["investigation_key"]
    case = build_case_data(key)
    assert len(case["timeline"]) == 2
    assert "money-network" in case["network_svg"]
    csv_text = evidence_csv(case)
    assert "Oregon transaction export" in csv_text
    assert "'=Formula-like text" in csv_text
    records = list(csv.DictReader(io.StringIO(csv_text)))
    assert float(records[0]["interest_score"]) == 70 and records[0]["amount"] == ""
    assert next(r for r in records if r["record_type"] == "penalty")["record_scope"] == "committee context only"

    captured = {}
    import cfor.queries.ask_database as ask_database

    monkeypatch.setattr(ask_database, "OLLAMA_MODEL", "local-test-model")

    def fake_call(messages, model):
        captured.update(json.loads(messages[1]["content"]))
        return "ok", "Observed facts\nOne attached transfer."

    monkeypatch.setattr(ask_database, "_call_messages", fake_call)
    generate_ai_brief(finding_id)
    assert captured["attached_transaction_records"][0]["transaction_id"] == "700"
    assert "attested_by" not in captured["attached_transaction_records"][0]
    assert captured["attached_penalty_record"] == []


def _save_case_finding(ids, name="Case A"):
    payload = {
        "pattern_type": "Cash comparison", "committee_ids": "1,2",
        "transaction_ids": ids, "explanation": "Review attached reports.",
        "interest_score": 75,
    }
    fid = stable_finding_id("investigation_patterns", payload)
    save_finding_review(
        finding_id=fid, source_module="investigation_patterns",
        finding_json=json.dumps(payload), investigation_name=name,
        review_label="unreviewed", notes="",
    )
    return fid


def test_reconciled_case_and_ai_keep_history_and_separate_side_totals(tmp_path, monkeypatch):
    from cfor.queries import ask_database
    from cfor.web import app

    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(tmp_path / "reviews.db"))
    path = tmp_path / "cash.db"
    monkeypatch.setattr(cfor.common, "DB_PATH", path)
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE transactions_all (
                TRAN_ID TEXT, FILER_ID TEXT, FILER TEXT, CONTRIBUTOR_PAYEE_COMMITTEE_ID TEXT,
                CONTRIBUTOR_PAYEE TEXT, transaction_direction TEXT, amount_num REAL,
                SUBTYPE TEXT, TRAN_STATUS TEXT, ORIGINAL_ID TEXT, is_default_visible INTEGER,
                tran_date_iso TEXT DEFAULT '2025-01-05', filed_date_iso TEXT DEFAULT '2025-01-06',
                due_date_iso TEXT DEFAULT '2025-02-01', is_complete INTEGER DEFAULT 1,
                is_deleted INTEGER DEFAULT 0
            );
            INSERT INTO transactions_all (TRAN_ID, FILER_ID, FILER, CONTRIBUTOR_PAYEE_COMMITTEE_ID,
                CONTRIBUTOR_PAYEE, transaction_direction, amount_num, SUBTYPE, TRAN_STATUS,
                ORIGINAL_ID, is_default_visible) VALUES
              ('101','1','A','2','B','money_out',1000,'Cash Expenditure','Original','101',1),
              ('102','1','A','2','B','money_out',1000,'Cash Expenditure','Amended','100',1),
              ('103','2','B','1','A','money_in',2000,'Cash Contribution','Original','103',1),
              ('100','1','A','2','B','money_out',2500,'Cash Expenditure','Original','100',0),
              ('104','2','B','','Donor','money_in',99,'Cash Contribution','Original','104',1);
            CREATE VIEW transactions AS SELECT * FROM transactions_all WHERE is_default_visible;
            CREATE TABLE filers (filer_id TEXT, filer TEXT);
            INSERT INTO filers VALUES ('1','A'),('2','B');
            CREATE TABLE committee_money_edges (
                edge_id INTEGER, transaction_id TEXT, source_committee_id TEXT,
                target_committee_id TEXT, transaction_date TEXT, amount REAL,
                reporter_role TEXT, subtype TEXT
            );
            INSERT INTO committee_money_edges VALUES
              (1, '101', '1', '2', '2025-01-05', 1000, 'source', 'Cash Expenditure'),
              (2, '102', '1', '2', '2025-01-05', 1000, 'source', 'Cash Expenditure'),
              (3, '103', '1', '2', '2025-01-05', 2000, 'target', 'Cash Contribution');
        """)
    fid = _save_case_finding("100,101,102,103,104,999")
    key = list_investigations()[0]["investigation_key"]
    case = build_case_data(key)
    assert [row["match_status"] for row in case["cash_groups"]] == ["combined"]
    assert case["sent_total"] == case["received_total"] == case["total_amount"] == 2000
    assert "$2,000.00" in case["network_svg"]
    assert case["missing_transaction_ids"] == ["999"]
    assert case["transactions"][0]["record_scope"] == "superseded"
    assert next(row["description"] for row in case["timeline"] if row["identifier"] == "104") == "Donor to B"
    records = list(csv.DictReader(io.StringIO(evidence_csv(case))))
    assert all(None not in row and None not in row.values() for row in records)
    group = next(row for row in records if row["record_type"] == "cash_group")
    assert group["transaction_ids"] == "101,102,103" and group["amount"] == "2000.0"
    with app.test_client() as client:
        for suffix in ("", "/report"):
            response = client.get(f"/investigations/{key}{suffix}")
            assert response.status_code == 200
            assert b"$2,000.00" in response.data and b"combined" in response.data
    captured = {}
    monkeypatch.setattr(ask_database, "OLLAMA_MODEL", "local-test-model")

    def fake_call(messages, model):
        captured.update(json.loads(messages[1]["content"]))
        return "ok", "Observed facts."

    monkeypatch.setattr(ask_database, "_call_messages", fake_call)
    generate_ai_brief(fid)
    assert captured["cash_groups"] == case["cash_groups"]
    assert captured["attached_transaction_records"][-1]["source_name"] == "Donor"
    assert "999" in captured["warnings"][0]

    _save_case_finding("101,102")
    update_finding_review(fid, investigation_name="Case A", review_label="unreviewed",
                          notes="", excluded=True, exclusion_reason="Old comparison")
    case = build_case_data(key)
    assert case["sent_total"] == 2000
    assert case["received_total"] == case["total_amount"] == 0
    assert case["cash_groups"][0]["match_status"] == "partial"
    assert case["cash_groups"][0]["other_ids"] == "103"
    assert case["missing_transaction_ids"] == []
    assert feedback_summary()[0]["false_positive_pct"] is None
    exported = list(csv.DictReader(io.StringIO(evidence_csv(case))))
    assert next(row for row in exported if row["record_id"] == fid)["excluded"] == "1"


def test_long_lists_recovered_from_legacy_review_payload(tmp_path, monkeypatch):
    from cfor.queries import saved_findings

    sidecar = tmp_path / "reviews.db"
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(sidecar))
    monkeypatch.setattr(cfor.common, "DB_PATH", tmp_path / "unavailable.db")
    ids = [str(i) for i in range(1000000, 1000800)]
    text = ", ".join(ids)
    _save_case_finding(text)
    key = list_investigations()[0]["investigation_key"]
    assert findings_for_investigation(key)[0]["transaction_ids"] == text
    with sqlite3.connect(sidecar) as conn:
        conn.execute("UPDATE finding_reviews SET transaction_ids=substr(transaction_ids,1,4000)")
    assert build_case_data(key)["missing_transaction_ids"] == ids
    assert saved_findings._query({"evidence_id": ids[-1]})[0][9] == text
