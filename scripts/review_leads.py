"""Blind comparison of Investigation Patterns' top 20 on the same public data.

Prepare with a trusted baseline investigation_patterns.py and the CFOR package
installed. Give the reviewer blind.csv only. Fill in its label column with
Follow up, Interesting, Explained, False positive, Duplicate or Unreviewed.
Leave uncertain items blank. Keep key.json separate until scoring.

Both rankings get the same public reports for each candidate payment, including
possible counterparts. Matching evidence is reviewed once. This compares the
selection of leads, not the original display or the committees' conduct.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
import csv
from functools import cache
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import secrets
import sqlite3
import tempfile
from unittest.mock import patch

from cfor.cash_ledger import prepare_ledger
from cfor.common import connect_ro
from cfor.queries import investigation_patterns as current

if __package__:
    from .benchmark_investigations import original
else:
    from benchmark_investigations import original


FIELDS = ("review_id", "panel", "focus", "public_reports", "label")
LABELS = {"unreviewed", "explained", "false_positive", "duplicate", "follow_up", "interesting"}
USEFUL = {"follow_up", "interesting"}
ARMS = ("before", "after")
TOP = 20


def _load_baseline(path):
    spec = importlib.util.spec_from_file_location("original_patterns", path)
    if not spec or not spec.loader:
        raise ValueError("Supply a trusted baseline Python module.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _rank(module, conn, focus, year, *, baseline):
    options = module._common_parameters(dict(
        committee_id=focus, start_date=f"{year}-01-01", end_date=f"{year}-12-31",
    ))
    raw = (module._return_flow_rows(conn, options) + module._two_step_rows(conn, options)
           + module._cycle_rows(conn, options))
    if baseline:
        return original(module, conn, options, raw)
    return module._ranked_candidates(conn, options, raw)


def _fingerprint(row):
    # Allow spreadsheet newline conversion, sorting and label changes.
    data = [row[key].replace("\r\n", "\n") for key in FIELDS[:-1]]
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()


def _sample(conn, baseline, committees, years, controls):
    rng = secrets.SystemRandom()
    rows = []
    panels = {}

    @cache
    def alias(committee):
        return "C" + secrets.token_hex(5)

    @cache
    def leg(edge):
        tx, day, amount, role, a, b, group, subtype = conn.execute("""
            SELECT e.transaction_id, e.transaction_date, e.amount, e.reporter_role,
                   e.source_committee_id, e.target_committee_id, m.edge_id, e.subtype
            FROM committee_money_edges e
            LEFT JOIN temp.cfor_cash_members m ON m.transaction_id = e.transaction_id
            WHERE e.edge_id = ?
        """, (edge,)).fetchone()
        reports = conn.execute("""
            SELECT transaction_id, transaction_date, amount, reporter_role,
                   CASE WHEN reporter_role='source' THEN 'Cash Expenditure' ELSE 'Cash Contribution' END
            FROM temp.cfor_cash_members WHERE edge_id = ? ORDER BY transaction_date, transaction_id
        """, (group,)).fetchall() if group is not None else [(tx, day, amount, role, subtype)]
        # Keep both reporters visible. A candidate grouping does not establish
        # that the different reports refer to the same payment.
        text = "\n".join(
            f"{alias(a)} to {alias(b)} | filed by {alias(a if side == 'source' else b)}"
            f" | #{tid} | {date} | ${value:,.2f} | {kind}"
            for tid, date, value, side, kind in reports
        )
        return text

    @cache
    def path_id(public_path):
        return "P" + secrets.token_hex(8)

    for year in years:
        for focus in committees:
            panel = "B" + secrets.token_hex(6)
            panels[panel] = {}
            seen = {}
            for arm, module in zip(ARMS, (baseline, current)):
                ranked = _rank(module, conn, focus, year, baseline=(arm == "before"))
                indices = list(range(min(TOP, len(ranked))))
                below = range(TOP, len(ranked))
                indices += rng.sample(below, min(controls, len(below)))
                slots = []
                for index in indices:
                    row = dict(ranked[index])
                    paths = []
                    for instance in row.get("instances", [row]):
                        paths.append("\n".join(leg(instance[k]) for k in ("edge_1", "edge_2", "edge_3")
                                               if instance[k] is not None))
                    reports = "\n\n".join(paths)
                    if reports not in seen:
                        rid = "R" + secrets.token_hex(8)
                        seen[reports] = rid
                        rows.append(dict(review_id=rid, panel=panel, focus=alias(focus),
                                         public_reports=reports, label=""))
                    slots.append(dict(rank=index + 1, review_id=seen[reports],
                                      paths=[path_id(path) for path in paths]))
                panels[panel][arm] = slots
    rng.shuffle(rows)
    return rows, dict(panels=panels, evidence={r["review_id"]: _fingerprint(r) for r in rows})


def prepare(output, baseline_module, committees, years, controls=0):
    """Build the entire packet before creating the destination. No case data."""
    if output.exists():
        raise FileExistsError(f"Choose a new directory. {output} already exists.")
    committees = list(dict.fromkeys(map(str, committees)))
    years = list(dict.fromkeys(years))
    if (not committees or not all(i.isdigit() for i in committees)
            or not years or not all(1000 <= y <= 9999 for y in years) or controls < 0):
        raise ValueError("Use numeric committee IDs, four-digit years and nonnegative controls.")
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "CFOR_REVIEWS_DB_PATH": str(Path(tmp) / "isolated.db")}), closing(connect_ro()) as conn:
        conn.row_factory = sqlite3.Row
        baseline = _load_baseline(baseline_module)
        prepare_ledger(conn)
        conn.execute("PRAGMA query_only = ON")
        rows, key = _sample(conn, baseline, committees, years, controls)
    output.mkdir(parents=True, exist_ok=False)
    with (output / "blind.csv").open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    with (output / "key.json").open("x", encoding="utf8") as stream:
        json.dump(key, stream, indent=2)
    return {"review_items": len(rows), "panels": len(key["panels"]),
            "instructions": "Label blind.csv only. Keep key.json separate until scoring."}


def _labels(folder, evidence):
    labels = {}
    with (folder / "blind.csv").open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != list(FIELDS):
            raise ValueError("Preserve all original blind.csv headers.")
        for row in reader:
            rid = row["review_id"]
            if (None in row or None in row.values() or rid in labels
                    or evidence.get(rid) != _fingerprint(row)):
                raise ValueError("Unexpected, duplicated or edited evidence in blind.csv.")
            label = row["label"].strip().lower().replace(" ", "_") or "unreviewed"
            if label not in LABELS:
                raise ValueError(f"Unknown label for {rid}. Choose from {sorted(LABELS)}.")
            labels[rid] = label
    if labels.keys() != evidence.keys():
        raise ValueError("Missing review items in blind.csv.")
    return labels


def score(folder):
    """Read the packet only. Never consult a database to calculate scores."""
    key = json.loads((folder / "key.json").read_text(encoding="utf8"))
    panels = key["panels"]
    labels = _labels(folder, key["evidence"])
    result = {"panels": len(panels), "unique_items": len(labels),
              "reviewed": sum(label != "unreviewed" for label in labels.values())}
    for arm in ARMS:
        totals = Counter()
        control = Counter()
        labeled_top = False
        useful_controls = []
        for panel in panels.values():
            seen = set()
            for slot in panel[arm]:
                counts = totals if slot["rank"] <= TOP else control
                rid = slot["review_id"]
                label = labels[rid]
                if rid in seen:
                    label = "duplicate"
                elif slot["rank"] <= TOP and label != "unreviewed":
                    labeled_top = True
                elif slot["rank"] > TOP and label in USEFUL:
                    useful_controls.append(rid)
                seen.add(rid)
                counts["shown"] += 1
                counts["useful" if label in USEFUL else label] += 1
        fields = ("shown", "useful", "duplicate", "unreviewed", "explained", "false_positive")
        # Divide by number of panels, not number of reviewed labels. A sparse
        # panel with two leads must not appear to deliver 20 useful results.
        result[arm] = {
            "top": {name: totals[name] for name in fields},
            "per_top_20_list": {
                name: round(totals[name] / len(panels), 2) for name in fields
            } if labeled_top else None,
            "below_cutoff": {name: control[name] for name in fields},
            "useful_below_cutoff_ids": sorted(useful_controls),
        }

    # A previously useful path is retained if the revised top 20 includes
    # that exact evidence inside a recurring sequence.
    lost = set()
    for panel in panels.values():
        retained = {path for slot in panel["after"] if slot["rank"] <= TOP for path in slot["paths"]}
        for slot in panel["before"]:
            if (slot["rank"] <= TOP and labels[slot["review_id"]] in USEFUL
                    and not retained.issuperset(slot["paths"])):
                lost.add(slot["review_id"])
    result["previously_useful_missing_from_top_20"] = sorted(lost)
    result["status"] = ("No human labels. No usefulness comparison yet." if not result["reviewed"]
                        else "Partial review. Unreviewed evidence remains." if result["reviewed"] < len(labels)
                        else "Complete reviewer judgments for this sample only.")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    build = commands.add_parser("prepare", help="Create a new blind review packet")
    build.add_argument("--baseline-module", type=Path, required=True, help="Trusted original investigation_patterns.py")
    build.add_argument("--committees", nargs="+", required=True)
    build.add_argument("--years", nargs="+", type=int, required=True)
    build.add_argument("--controls", type=int, default=0, help="Random items after rank 20 per list")
    build.add_argument("--output", type=Path, required=True)
    commands.add_parser("score", help="Score labeled blind.csv").add_argument("folder", type=Path)
    args = parser.parse_args()
    try:
        report = score(args.folder) if args.action == "score" else prepare(
            args.output, args.baseline_module, args.committees, args.years, args.controls)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
