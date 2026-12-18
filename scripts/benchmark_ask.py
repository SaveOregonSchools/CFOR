"""Measure Ask end-to-end against synthetic data. No live data or server calls."""
from __future__ import annotations

import argparse
from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3
import statistics
import tempfile
import time
from unittest.mock import patch

import cfor.common
from cfor.queries import ask_database as ask


def fixture(path):
    """Construct an adversarial public-records example outside the user's database."""
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript("""
            CREATE TABLE filers (filer_id TEXT, filer TEXT, filer_norm TEXT);
            INSERT INTO filers VALUES ('1','Alpha','alpha'), ('1','Alpha PAC','alpha pac'),
              ('2','Beta','beta'), ('3','Common','common'), ('4','Common','common');
            CREATE TABLE transactions_all (
                filer_id TEXT, filer TEXT, tran_id TEXT, tran_date_iso TEXT, subtype TEXT,
                amount_num REAL, contributor_payee TEXT, original_id TEXT, version_count INTEGER,
                tran_status TEXT, is_current_version INTEGER, is_deleted INTEGER,
                is_complete INTEGER, private_note TEXT DEFAULT 'private',
                contributor_payee_committee_id TEXT, contributor_payee_norm TEXT,
                transaction_direction TEXT
            );
            INSERT INTO transactions_all(filer_id,filer,tran_id,tran_date_iso,subtype,
                amount_num,contributor_payee,original_id,version_count,tran_status,
                is_current_version,is_deleted,is_complete) VALUES
              ('1','Alpha','1','2025-01-01','Cash Contribution',20.08,'Donor','1',1,'Original',1,0,1),
              ('1','Alpha PAC','2','2025-12-31','Cash Contribution',10.11,'Donor','2',1,'Original',1,0,1),
              ('1','Alpha','3','2026-01-01','Cash Contribution',300,'Donor','3',1,'Original',1,0,1),
              ('2','Beta','4','2025-06-01','Cash Contribution',20,'Donor','4',1,'Original',1,0,1),
              ('2','Beta','5','2025-06-01','In-Kind Contribution',50,'Supplies','5',1,'Original',1,0,1),
              ('2','Beta','6','2025-06-01','Return or Refund of Contribution',100,'Refund','6',1,'Original',1,0,1),
              ('2','Beta','7','2025-06-01','Cash Contribution',500,'Pending','7',1,'Original',1,0,0),
              ('3','Common','8','2025-06-01','Cash Contribution',NULL,'Unknown','8',1,'Original',1,0,1),
              ('4','Common','9','2025-06-01','Cash Contribution',0,'Zero','9',1,'Original',1,0,1),
              ('1','Alpha','10','2025-03-01','Cash Expenditure',1000,'Vendor','10',1,'Original',1,0,1),
              ('1','Alpha','11','2025-03-02','Cash Expenditure',1200,'Vendor','11',2,'Original',0,0,1),
              ('1','Alpha','12','2025-03-03','Cash Expenditure',1000,'Vendor','11',2,'Amended',1,0,1),
              ('1','Alpha','13','2025-03-02','Cash Expenditure',1001,'Gone','13',2,'Original',0,0,1),
              ('1','Alpha','14','2025-03-04','Cash Expenditure',1001,'Gone','13',2,'Deleted',1,1,1);
            UPDATE transactions_all SET contributor_payee_norm = lower(contributor_payee),
                transaction_direction = CASE WHEN subtype = 'Cash Expenditure' THEN 'money_out' ELSE 'money_in' END;
            CREATE VIEW v_transactions_current_all AS SELECT * FROM transactions_all WHERE is_current_version;
            CREATE VIEW transactions_non_deleted AS SELECT * FROM v_transactions_current_all WHERE NOT is_deleted;
            CREATE VIEW transactions AS SELECT * FROM transactions_non_deleted WHERE is_complete;
            CREATE TABLE committee_money_edges (
                edge_id INTEGER PRIMARY KEY, transaction_id TEXT, transaction_date TEXT,
                source_committee_id TEXT, source_committee_name TEXT, target_committee_id TEXT,
                target_committee_name TEXT, reporter_role TEXT, subtype TEXT, amount REAL);
            INSERT INTO committee_money_edges VALUES
                (1,'A','2025-03-01','1','Alpha','2','Beta','source','Cash Expenditure',1000),
                (2,'B','2025-03-01','1','Alpha','2','Beta','source','Cash Expenditure',1000),
                (3,'C','2025-03-01','1','Alpha','2','Beta','target','Cash Contribution',2000),
                (4,'D','2025-03-02','2','Beta','1','Alpha','target','Cash Contribution',50),
                (5,'E','2025-03-02','2','Beta','1','Alpha','source','Cash Expenditure',50),
                (6,'F','2025-12-31','2','Beta','3','Common','source','Cash Expenditure',20),
                (7,'G','2026-01-01','2','Beta','3','Common','target','Cash Contribution',20),
                (8,'H','2025-05-01','3','Common','1','Alpha','source','Cash Expenditure',9),
                (9,'I','2025-05-01','3','Common','1','Alpha','source','Cash Expenditure',9),
                (10,'J','2025-05-01','3','Common','1','Alpha','target','Cash Contribution',9);
            CREATE TABLE campaign_finance_penalties (
                filer_id TEXT, filer_name TEXT, case_number TEXT, violation TEXT, status TEXT,
                penalty_amount REAL, final_order_date TEXT);
            INSERT INTO campaign_finance_penalties VALUES
                ('1','Alpha','X','Late','Case Closed - No Violation',0,'2025-03-01'),
                ('3','Common','Z','Late','Case Closed - Payment Received',20,'2025-05-01');
        """)


# Each case compares the ordered values, including NULL, or expects a clarification.
CASES = [
    ("Top 2 committees by cash contributions received in 2025", "filer_id total_amount", [("1", 30.19), ("2", 20)]),
    ("Top 2 committees by contributions in 2025", "filer_id total_amount", [("2", 70), ("1", 30.19)]),
    ("Top 2 committees by in-kind contributions in 2025", "filer_id total_amount", [("2", 50)]),
    ("Gross receipts for filer 2 in 2025", "gross_receipts contributions", [(170, 70)]),
    ("Cash contributions to filer 1 in 2026", "filer_id total_amount", [("1", 300)]),
    ('Totals for "Alpha PAC" in 2025', "filer_id disbursements", [("1", 2000)]),
    ("Contributions to filer 3 in 2025", "total_amount known_amounts", [(None, 0)]),
    ("Contributions to filer 4 in 2025", "total_amount known_amounts", [(0, 1)]),
    ("Cash expenditures by payee for filer 1 of at least $1,000 in 2025", "payee total_amount report_count", [("Vendor", 2000, 2)]),
    ("Cash expenditures by payee for filer 1 over $1,000 in 2025", "total_amount", []),
    ("Top donors to filer 1 in 2025", "donor total_amount", [("Donor", 30.19)]),
    ("Compare amendments for filer 1 in 2025", "original_id latest_id amount_change", [("11", "12", -200)]),
    ("Show penalty case status for filer 1 in 2025", "case_number status", [("X", "Case Closed - No Violation")]),
    ("How much did PAC 1 pay to PAC 2 in 2025?", "filer_id reported_amount report_count", [("1", 2000, 2)]),
    ("How much did PAC 2 receive from PAC 1 in 2025?", "filer_id reported_amount report_count", [("2", 2000, 1)]),
    ("What moved from PAC 1 to PAC 2?", "reported_paid reported_received match_status", [(2000, 2000, "combined")]),
    ("What moved from PAC 2 to PAC 1?", "reported_paid reported_received match_status", [(50, 50, "matched")]),
    ("Transfers between PAC 2 and PAC 3 in 2025", "match_status evidence_ids", [("possible", "F,G")]),
    ('Totals for "Common" in 2025', None, "Several committees"),
    ("Prove illegal activity by PAC 1", None, "misconduct"),
    ("Forecast totals for filer 2 in 2040", None, "predict"),
    ("Top 10 contributions from Portland in 2025", None, "Could not apply"),
    ("Top 501 committees by contributions", None, "500"),
    ("Gross receipts for filer 1 in 2025 excluding refunds", None, "filter"),
]


def check(case):
    question, fields, expected = case
    try:
        headers, rows = ask.run({"question": question, "sql_mode": "research"})
    except ValueError as exc:
        if not fields and expected in str(exc):
            return
        raise AssertionError(f"{question} -> {exc}") from exc
    if fields is None:
        raise AssertionError(f"{question} should prompt for clarification.")
    if not set(fields.split()) <= set(headers):
        raise AssertionError(f"{question} -> unexpected columns {headers!r}")
    indexes = [headers.index(field) for field in fields.split()]
    actual = [tuple(row[i] for i in indexes) for row in rows]
    if actual != expected:
        raise AssertionError(f"{question} -> {actual!r}, expected {expected!r}")


def benchmark(repeat):
    durations = {"first_pass": [], "repeated": []}
    failures = []
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "ask.db"
        fixture(path)
        with (patch.object(cfor.common, "DB_PATH", path),
              patch.object(ask, "OLLAMA_MODEL", "offline"),
              patch.object(ask, "_call_messages", side_effect=AssertionError("Unexpected model call")) as model,
              patch.object(ask, "_repair", side_effect=AssertionError("Unexpected repair")) as repair):
            for index in range(repeat + 1):
                for case in CASES:
                    start = time.perf_counter()
                    try:
                        check(case)
                    except AssertionError as exc:
                        failures.append(str(exc))
                    durations["repeated" if index else "first_pass"].append((time.perf_counter() - start) * 1000)
    result = {"cases": len(CASES), "clarifications": sum(not fields for _, fields, _ in CASES),
              "runs": repeat + 1, "model_calls": model.call_count, "repairs": repair.call_count,
              "wrong": len(failures), "errors": sorted(set(failures))}
    for name, values in durations.items():
        result[name] = {"median_ms": round(statistics.median(values), 3),
                        "p95_ms": round(sorted(values)[math.ceil(len(values) * .95) - 1], 3)}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, default=10, help="Warm passes after the first pass")
    result = benchmark(max(1, parser.parse_args().repeat))
    print(json.dumps(result, indent=2))
    raise SystemExit(bool(result["wrong"]))
