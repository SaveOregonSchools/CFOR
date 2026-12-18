"""Exercise Ask against a disposable CFOR fixture. Network requests are opt-in.

--live-model --baseline-module <trusted ask_database.py from commit 1529f78>
sends only synthetic questions and the public guide to the configured model.
The default run is offline, and fails if any model is needed.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import importlib.util
import json
from pathlib import Path
from statistics import median
import sqlite3
import tempfile
from time import perf_counter
from unittest.mock import patch
from urllib.request import urlopen

import cfor.common as common
from cfor.investigation_schema import create_investigation_tables
from cfor.queries import ask_database as ask

# Each expected row lists the required evidence. Extra columns and SQL aliases
# are ignored. Row count and order matter. Distinct IDs risk no overlap with
# the fixture amounts, even if a model emits the columns in a different order.
CASES = (
    ("Top 2 filers by cash contributions received in 2025", [("910002", 3200), ("910001", 625)]),
    ("Top 2 filers by contributions received in 2025", [("910001", 4125), ("910002", 3200)]),
    ("Top 2 filers by in-kind contributions received in 2025", [("910001", 3500)]),
    ("Filer 910001 cash expenditures of at least $1,000 by payee in 2025",
     [("Beta", 2000), ("Paper Supply", 1125)]),
    ("Which committees received the most money from other committees in 2025?",
     [("910002", 3200), ("910001", 625)]),
    ("How much did PAC 910001 send to PAC 910002 in 2025?", [(2000,)]),
    ("How much did PAC 910002 receive from PAC 910001 in 2025?", [(2000,)]),
    ("Top 2 donors to filer 910002 in 2025", [("Alpha", 2000), ("Gamma", 1200)]),
    ("Show waived penalty cases in 2025", [("W-001",)]),
    ("What moved between PAC 910001 and PAC 910002 in 2025?", [(625,), (2000,)]),
    ("Show penalty case status for filer 910002 in 2025", [("P-002",)]),
    ("Show penalty case status for filer 910001 in 2025", [("W-001",)]),
    ("How much did filer 910003 receive in contributions in 2024?", [(9000,)]),
    ("Cash contributions to filer 910002 in 2025", [(3200,)]),
    ("Gross receipts for filer 910002 in 2025", [(8300,)]),
    ("Show cash expenditures by payee for filer 910003 in 2025", [("Beta", 1200)]),
)


def fixture(path):
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript("""
            CREATE TABLE transactions_all (
              TRAN_ID TEXT, ORIGINAL_ID TEXT, source_line_number INTEGER, TRAN_STATUS TEXT,
              tran_date_iso TEXT, filed_date_iso TEXT, FILER_ID TEXT, FILER TEXT,
              CONTRIBUTOR_PAYEE_COMMITTEE_ID TEXT, CONTRIBUTOR_PAYEE TEXT,
              contributor_payee_norm TEXT, transaction_direction TEXT, SUBTYPE TEXT, amount_num REAL,
              ATTEST_BY_NAME TEXT, FILED_BY_NAME TEXT, PURPOSE_CODES TEXT, is_default_visible INTEGER
            );
            CREATE VIEW transactions AS SELECT * FROM transactions_all WHERE is_default_visible=1;
            CREATE VIEW v_transactions_analysis AS SELECT * FROM transactions;
            CREATE TABLE filers(filer_id TEXT, filer TEXT, filer_norm TEXT);
            CREATE TABLE campaign_finance_penalties(
              filer_id TEXT, filer_name TEXT, case_number TEXT, violation TEXT,
              penalty_amount REAL, status TEXT, final_order_date TEXT, violation_year INTEGER);
            INSERT INTO campaign_finance_penalties VALUES
              ('910001','Alpha','W-001','type',85,'Case Closed - Penalty Waived/Mitigation','2025-02-05',2025),
              ('910002','Beta','P-002','type',90,'Case Closed - Payment Received','2025-03-05',2025);
        """)
        names = {"910001":"Alpha", "910002":"Beta", "910003":"Gamma"}
        conn.executemany("INSERT INTO filers VALUES (?,?,?)",
                         [(key, name, name.lower()) for key, name in names.items()] +
                         [("910001", "Old Alpha", "old alpha")])
        out, inc = "Cash Expenditure", "Cash Contribution"
        for n, (day, filer, other, kind, amount) in enumerate((
            ("2025-02-03","910001","910002",out,1000),
            ("2025-02-03","910001","910002",out,1000),
            ("2025-02-03","910002","910001",inc,2000),
            ("2025-03-02","910002","910001",out,625),
            ("2025-03-04","910001","910002",inc,625),
            ("2025-04-01","910002","910003",inc,1200),
            ("2025-04-01","910003","910002",out,1200),
            ("2025-05-03","910001","Desk Shop",out,850),
            ("2025-05-03","910001","Paper Supply",out,1125),
            ("2025-05-06","910001","910003","In-Kind Contribution",3500),
            ("2025-08-02","910002","Overpayment","Return or Refund of Contribution",5100),
            ("2024-09-04","910003","Outside year",inc,9000),
        ), 1):
            counterparty = names.get(other, other)
            conn.execute("""INSERT INTO transactions_all VALUES
                 (?,?,?,'Original',?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL,1)""",
                 (str(n),str(n),n,day,day,filer,names[filer],other if other in names else None,
                  counterparty,counterparty.lower(),"money_out" if kind==out else "money_in",kind,amount))
        create_investigation_tables(conn)
        conn.commit()


def matches(rows, expected):
    return len(rows) == len(expected) and all(
        all(value in row for value in required) for row, required in zip(rows, expected))


def measure(module, mode, verbose):
    times = []
    passed = 0
    for question, expected in CASES:
        start = perf_counter()
        headers, rows = module.run({"question": question, "sql_mode":mode})
        times.append(perf_counter()-start)
        if verbose and mode == "generate":
            print(rows[0][:2])
        if headers[:2] == ["generated_sql", "sql_status"]:
            headers, rows = headers[2:], [r[2:] for r in rows if r[2:]]
        if headers[:2] == ["question", "status"]:
            rows = []
        ok = matches(rows, expected)
        passed += int(ok)
        print(mode, "pass" if ok else "miss", round(times[-1]*1000, 2), "ms", question, flush=True)
        if verbose or not ok:
            print(headers, rows[:5])
    print(f"{mode} {passed}/{len(CASES)} first {times[0]*1000:.2f} ms, "
          f"median {median(times)*1000:.2f} ms, total {sum(times)*1000:.2f} ms")
    return passed


def check_topics():
    topics = ("contributions", "contributions", "contributions", "expenses", "received",
              "paid", "received", "donors", "penalties", "movement", "penalties",
              "penalties", "contributions", "contributions", "totals", "expenses")
    times, passed = [], 0
    for (question, _), expected in zip(CASES, topics, strict=True):
        start = perf_counter()
        got = ask._infer_topic(question, ask.OLLAMA_MODEL)
        times.append(perf_counter() - start)
        if got == expected:
            passed += 1
        else:
            print("Topic miss", question, "expected", expected, "selected", got, flush=True)
    print(f"Direct topic selection {passed}/{len(topics)} median {median(times)*1000:.2f} ms")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-module", type=Path)
    parser.add_argument("--live-model", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    if bool(args.baseline_module) != args.live_model:
        parser.error("Provide both --live-model and a trusted --baseline-module, or neither.")
    with tempfile.TemporaryDirectory() as tmp, patch.object(common, "DB_PATH", Path(tmp)/"synthetic.db"):
        fixture(common.DB_PATH)
        if args.live_model:
            spec = importlib.util.spec_from_file_location("baseline_ask", args.baseline_module)
            old = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(old)
            if not old.OLLAMA_ENDPOINTS or not old.OLLAMA_MODEL:
                parser.error("Configure Ollama first.")
            old.OLLAMA_ENDPOINTS = old.OLLAMA_ENDPOINTS[:1]
            base = old.OLLAMA_ENDPOINTS[0].removesuffix("/api/chat")
            with urlopen(base+"/api/ps", timeout=5) as response:
                loaded = json.load(response)["models"]
                if any(m["name"] != old.OLLAMA_MODEL for m in loaded):
                    parser.error("Another model is loaded. Benchmark on an idle server.")
            with urlopen(base+"/api/tags", timeout=5) as response:
                if old.OLLAMA_MODEL not in {m["name"] for m in json.load(response)["models"]}:
                    parser.error("Configured model is not installed.")
            print("Baseline", old.OLLAMA_MODEL, "initially loaded", bool(loaded))
            with patch.object(old, "_call_messages", wraps=old._call_messages) as calls:
                measure(old, "generate", args.verbose)
                print("Baseline generation and repair calls", calls.call_count)
            with patch.object(ask, "OLLAMA_ENDPOINTS", old.OLLAMA_ENDPOINTS):
                check_topics()
                print("Revised advanced SQL")
                with patch.object(ask, "_call_messages", wraps=ask._call_messages) as calls:
                    measure(ask, "generate", args.verbose)
                    print("Revised generation and repair calls", calls.call_count)
        with patch.object(ask, "_call_messages", side_effect=AssertionError("Unexpected model call")):
            if measure(ask, "research", args.verbose) != len(CASES):
                raise SystemExit(1)


if __name__ == "__main__":
    main()
