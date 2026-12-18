import sqlite3
import html
import json
import re

import pytest

import cfor.common
from cfor.investigation_schema import create_investigation_tables
from cfor.queries import investigation_patterns
from cfor.review_store import save_finding_review, update_finding_review


COLUMNS_SQL = """
CREATE TABLE transactions (
    source_line_number INTEGER,
    TRAN_ID TEXT,
    ORIGINAL_ID TEXT,
    TRAN_STATUS TEXT,
    tran_date_iso TEXT,
    FILER_ID TEXT,
    FILER TEXT,
    CONTRIBUTOR_PAYEE TEXT,
    CONTRIBUTOR_PAYEE_COMMITTEE_ID TEXT,
    amount_num REAL,
    SUBTYPE TEXT,
    transaction_direction TEXT,
    filed_date_iso TEXT,
    ATTEST_BY_NAME TEXT,
    FILED_BY_NAME TEXT
)
"""


def _insert(
    conn,
    line,
    transaction_id,
    original_id,
    date,
    filer_id,
    filer,
    other_id,
    other,
    amount,
    direction,
    person,
    status="Original",
):
    conn.execute(
        "INSERT INTO transactions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            line,
            transaction_id,
            original_id,
            status,
            date,
            filer_id,
            filer,
            other,
            other_id,
            amount,
            "Cash Expenditure" if direction == "money_out" else "Cash Contribution",
            direction,
            f"{date} 12:00:00",
            person,
            person,
        ),
    )


@pytest.fixture()
def investigation_db(tmp_path, monkeypatch):
    db_path = tmp_path / "investigation.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(COLUMNS_SQL)

        # A -> B and its matching recipient-side report.
        _insert(conn, 1, "100", "100", "2026-01-01", "1", "Committee A", "2", "Committee B", 1000, "money_out", "Shared Person")
        _insert(conn, 2, "101", "101", "2026-01-01", "2", "Committee B", "1", "Committee A", 1000, "money_in", "Shared Person")

        # B -> A produces a return-flow finding.
        _insert(conn, 3, "102", "102", "2026-02-01", "2", "Committee B", "1", "Committee A", 900, "money_out", "Shared Person")
        _insert(conn, 4, "103", "103", "2026-02-01", "1", "Committee A", "2", "Committee B", 900, "money_in", "Shared Person")

        # A -> B -> C produces a two-step finding.
        _insert(conn, 5, "200", "200", "2026-03-01", "1", "Committee A", "2", "Committee B", 500, "money_out", "Shared Person")
        _insert(conn, 6, "201", "201", "2026-03-02", "2", "Committee B", "3", "Committee C", 480, "money_out", "Shared Person")

        # A -> B -> C -> A produces a cycle finding.
        _insert(conn, 7, "300", "300", "2026-04-01", "1", "Committee A", "2", "Committee B", 700, "money_out", "Shared Person")
        _insert(conn, 8, "301", "301", "2026-04-02", "2", "Committee B", "3", "Committee C", 690, "money_out", "Shared Person")
        _insert(conn, 9, "302", "302", "2026-04-03", "3", "Committee C", "1", "Committee A", 680, "money_out", "Different Person")

        # Rare duplicate ORIGINAL_ID: only the newest transaction belongs in the ledger.
        _insert(conn, 10, "500", "500", "2026-05-01", "1", "Committee A", "4", "Committee D", 100, "money_out", "Shared Person")
        _insert(conn, 11, "501", "500", "2026-05-01", "1", "Committee A", "4", "Committee D", 150, "money_out", "Shared Person")

        create_investigation_tables(conn)

    monkeypatch.setattr(cfor.common, "DB_PATH", db_path)
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(tmp_path / "reviews.db"))
    return db_path


def test_schema_uses_current_version_and_deduplicates_mirror_reports(investigation_db) -> None:
    with sqlite3.connect(investigation_db) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM committee_money_edges WHERE original_id = '500'"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT transaction_id, amount FROM committee_money_edges WHERE original_id = '500'"
        ).fetchone() == ("501", 150.0)

        mirrored = conn.execute(
            """
            SELECT transaction_id, corroborated_by_other_committee
            FROM v_committee_money_edges
            WHERE source_committee_id = '1'
              AND target_committee_id = '2'
              AND transaction_date = '2026-01-01'
            """
        ).fetchall()
        assert mirrored == [("100", 1)]


def test_return_flow_detector_is_explainable(investigation_db) -> None:
    rows = investigation_patterns._query(
        {
            "committee_id": "1",
            "pattern_type": "return_flow",
            "start_date": "2026-01-01",
            "end_date": "2026-02-28",
            "min_amount": "800",
            "max_days": "60",
            "min_similarity": "80",
            "max_rows": "20",
        }
    )

    assert len(rows) == 1
    assert rows[0][1] == "Return flow"
    assert rows[0][12] == "Shared Person"
    assert rows[0][13] == 2
    assert rows[0][14] == "100, 101, 102, 103"
    assert "Committee B (2) to Committee A (1) ($900.00)" in rows[0][15]
    assert "Separate payments" in rows[0][15]


def test_excluding_exact_finding_suppresses_repeat(investigation_db) -> None:
    form = {
        "committee_id": "1", "pattern_type": "return_flow",
        "start_date": "2026-01-01", "end_date": "2026-02-28",
        "min_amount": "800", "max_days": "60", "min_similarity": "80",
        "max_rows": "20",
    }
    row = investigation_patterns._query(form)[0]
    encoded = re.search(r'name="finding_json" value="([^"]+)"', row[-1]).group(1)
    payload = json.loads(html.unescape(encoded))
    save_finding_review(
        finding_id=row[-2], source_module="investigation_patterns",
        finding_json=json.dumps(payload), investigation_name="Suppression test",
        review_label="false_positive", notes="Known duplicate presentation.",
    )
    update_finding_review(
        row[-2], investigation_name="Suppression test",
        review_label="false_positive", notes="Known duplicate presentation.",
        excluded=True, exclusion_reason="Exact finding reviewed.",
    )

    assert investigation_patterns._query(form) == []


@pytest.mark.parametrize(
    ("pattern_type", "start_date", "end_date", "expected_label"),
    [
        ("two_step", "2026-03-01", "2026-03-31", "Two-step path"),
        ("cycle", "2026-04-01", "2026-04-30", "Three-committee cycle"),
    ],
)
def test_path_detectors(investigation_db, pattern_type, start_date, end_date, expected_label) -> None:
    rows = investigation_patterns._query(
        {
            "committee_id": "1",
            "pattern_type": pattern_type,
            "start_date": start_date,
            "end_date": end_date,
            "min_amount": "400",
            "max_days": "30",
            "min_similarity": "90",
            "max_rows": "20",
        }
    )

    assert len(rows) == 1
    assert rows[0][1] == expected_label
    assert "Committee C (3)" in rows[0][7]
