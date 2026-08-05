#!/usr/bin/env python3
"""Import Oregon Open Data campaign-finance penalty notices into CFOR."""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

from cfor.penalty_schema import import_penalty_notices


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = PROJECT_ROOT / "data" / "oregon_cf.db"
DEFAULT_INCOMING = PROJECT_ROOT / "data" / "incoming"


def _latest_default_export() -> Path:
    candidates = sorted(
        DEFAULT_INCOMING.glob("Campaign_Finance_Penalty_Notices_*.csv"),
        key=lambda path: (path.stat().st_mtime_ns, path.name),
        reverse=True,
    )
    if not candidates:
        raise FileNotFoundError(
            "No Campaign_Finance_Penalty_Notices_*.csv file was found in "
            f"{DEFAULT_INCOMING}. Pass --input explicitly."
        )
    return candidates[0]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        type=Path,
        help="Penalty CSV. Defaults to the newest matching file in data/incoming.",
    )
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    args = parser.parse_args()

    csv_path = (args.input or _latest_default_export()).resolve()
    db_path = args.db.resolve()
    if not db_path.is_file():
        raise FileNotFoundError(f"CFOR database not found: {db_path}")

    with sqlite3.connect(db_path) as conn:
        stats = import_penalty_notices(conn, csv_path)
        conn.execute("ANALYZE campaign_finance_penalties")

    print(f"Imported {stats['rows']:,} penalty notices from {stats['source_file']}.")
    if stats["matched_filers"] is None:
        print(f"Source contains {stats['distinct_filers']:,} distinct ORESTAR filer IDs.")
    else:
        unmatched = stats["distinct_filers"] - stats["matched_filers"]
        print(
            f"Matched {stats['matched_filers']:,} of {stats['distinct_filers']:,} "
            f"penalty filers to CFOR by ORESTAR filer ID ({unmatched:,} unmatched)."
        )
    print(
        "Final-order coverage: "
        f"{stats['coverage_start']} through {stats['coverage_end']}; "
        f"total assessed amount in source: ${stats['penalty_total']:,.2f}."
    )


if __name__ == "__main__":
    main()
