"""Compare evidence quality on the busiest committees, with an isolated review file.

Run with the CFOR package installed. Optionally pass --baseline-module pointing to
the unmodified investigation_patterns.py from 1529f78 (trusted code only).
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import statistics
import tempfile
from time import perf_counter
from unittest.mock import patch

from cfor.cash_ledger import prepare_ledger
from cfor.common import connect_ro
from cfor.queries import investigation_patterns as patterns


def original(module, conn, opts, raw):
    cache = {}

    def order(row):
        ids = [row[k] for k in ("a_id", "b_id", "c_id") if row[k]]
        shared = module._shared_filing_people(conn, ids, row["first_date"], row["last_date"], cache)
        score = module._score(row, bool(shared), opts["max_days"])
        return (-score, row["first_date"], module._committee_label(row["a_name"], row["a_id"]),
                module._committee_label(row["b_name"], row["b_id"]))

    return sorted(raw, key=order)[:opts["max_rows"]]


def benchmark(conn, focus, period, module, baseline, observations, depth, repeats):
    totals = Counter()
    elapsed = []
    for i, committee in enumerate(focus * repeats):
        opts = module._common_parameters(dict(committee_id=committee, start_date=period[0], end_date=period[1]))
        start = perf_counter()
        raw = (module._return_flow_rows(conn, opts) + module._two_step_rows(conn, opts)
               + module._cycle_rows(conn, opts))
        ranked = (original(module, conn, opts, raw) if baseline
                  else module._ranked_candidates(conn, opts, raw))
        elapsed.append((perf_counter() - start) * 1000)
        if i >= len(focus):
            continue
        seen = set()
        for row in ranked[:depth]:
            keys = tuple(row[k] for k in ("edge_1", "edge_2", "edge_3") if row[k] is not None)
            types = {observations[k][0] for k in keys}
            path = tuple(observations[k][1] for k in keys)
            totals["shown"] += 1
            totals["in_kind"] += int("In-Kind Contribution" in types)
            totals["repeat_if_grouped"] += int(path in seen)
            totals["same_day"] += int(row["elapsed_days"] == 0)
            if not baseline:
                totals[row["queue"]] += 1
                totals["recurring"] += int(bool(row.get("instances")))
            seen.add(path)
    return {**totals, "median_ms": round(statistics.median(elapsed), 2),
            "ms_per_pass": round(sum(elapsed) / repeats, 2)}


def check_reporting(conn):
    """Count the raw screens over the full installed data before UI caps."""
    from cfor.queries import reporting_review as report, oregon_law_review as law

    ids = [r[0] for r in conn.execute("SELECT DISTINCT filer_id FROM transactions WHERE filer_id<>''")]
    late = "julianday(filed_date_iso) - julianday(due_date_iso) >= 7"
    result = {
        "old_delay_screen": conn.execute(f"SELECT count(*) FROM transactions WHERE {late}").fetchone()[0],
        "old_cluster_screen": conn.execute(f"""SELECT count(*) FROM (
            SELECT filer_id FROM transactions WHERE {late}
            GROUP BY filer_id, date(filed_date_iso) HAVING count(*)>=10)""").fetchone()[0],
    }
    opts = dict(report._options({"filer_ids": "1"}), filer_ids=ids, max_rows=1_000_000)
    result["delays"] = len(report._late_filing_rows(conn, opts))
    result["clusters"] = len(report._bulk_cluster_rows(conn, opts))
    changes = report._amendment_rows(conn, opts)
    result["changes"] = len(changes)
    result["amount_change_at_least_100"] = sum((r["amount_change"] or 0) >= 100 for r in changes)
    revisions = report._revision_rows(conn, opts)
    result["linked_revisions"] = len(revisions)
    result["changed_committee_id"] = sum(r["severity"] == "attention" for r in revisions)
    rules = dict(law._options({"filer_ids": "1"}), filer_ids=ids, max_rows=1_000_000)
    result["contributor_details"] = len(law._contributor_detail_rows(conn, rules))
    rules["rule_id"] = "or_contributor_detail_over_100"
    result["including_uncertain_details"] = len(law._contributor_detail_rows(conn, rules))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-module", type=Path)
    parser.add_argument("--year", type=int, default=2024)
    parser.add_argument("--committees", type=int, default=10)
    parser.add_argument("--depth", type=int, default=50)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--check-reporting", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.depth <= 500 or min(args.committees, args.repeats) < 1:
        parser.error("Choose 1–500 positions per list and at least one committee and pass.")
    period = (f"{args.year}-01-01", f"{args.year}-12-31")
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "CFOR_REVIEWS_DB_PATH": str(Path(tmp) / "scratch.db")}), closing(connect_ro()) as conn:
        conn.row_factory = sqlite3.Row
        focus = [r[0] for r in conn.execute("""
            SELECT source_committee_id, COUNT(*) AS n FROM v_committee_money_edges
            WHERE transaction_date BETWEEN ? AND ? GROUP BY 1 ORDER BY n DESC, 1 LIMIT ?
        """, (*period, args.committees))]
        start = perf_counter()
        prepare_ledger(conn)
        output = {"committees": len(focus), "year": args.year, "depth": args.depth,
                  "repeats": args.repeats,
                  "setup_ms": round((perf_counter()-start)*1000, 2)}
        if not focus:
            parser.error("There are no committees for this period.")
        conn.execute("PRAGMA query_only = ON")
        output["groups"] = dict(conn.execute("SELECT match_status, COUNT(*) FROM cfor_cash_flows GROUP BY 1"))
        output["observations"] = conn.execute(
            "SELECT COUNT(*) FROM cfor_cash_members").fetchone()[0]
        observations = {r[0]: (r[1], r[2]) for r in conn.execute("""
            SELECT e.edge_id, e.subtype, COALESCE(m.edge_id,e.edge_id) FROM committee_money_edges e
            LEFT JOIN cfor_cash_members m ON m.transaction_id=e.transaction_id""")}
        if args.baseline_module:
            spec = importlib.util.spec_from_file_location("old_patterns", args.baseline_module)
            old = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(old)
            output["before"] = benchmark(conn, focus, period, old, True, observations, args.depth, args.repeats)
        output["after"] = benchmark(conn, focus, period, patterns, False, observations, args.depth, args.repeats)
        if args.check_reporting:
            output["reporting"] = check_reporting(conn)
        print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
