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
    assert (summary, model) == ("Observed facts only.", "local-test-model")
    finding = findings_for_investigation(key)[0]
    assert finding["ai_summary"] == "Observed facts only."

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
