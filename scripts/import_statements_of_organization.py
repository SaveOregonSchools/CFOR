#!/usr/bin/env python3
"""Import Oregon Statement of Organization history into CFOR."""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

from cfor.investigation_schema import create_investigation_tables
from cfor.statement_schema import import_statements_of_organization


def _newest_default() -> Path | None:
    candidates = list(Path("imports/Statements").glob("*.csv"))
    return max(candidates, key=lambda path: path.stat().st_mtime) if candidates else None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Import Oregon Statement of Organization history."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=_newest_default(),
        help="Statement CSV (default: newest imports/Statements/*.csv)",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=Path("data/oregon_cf.db"),
        help="SQLite database path (default: data/oregon_cf.db)",
    )
    parser.add_argument(
        "--skip-investigation-rebuild",
        action="store_true",
        help="Import source tables without rebuilding derived investigation data.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.input is None:
        raise SystemExit(
            "No CSV found in imports/Statements; pass the source with --input."
        )
    csv_path = args.input.expanduser().resolve()
    db_path = args.db.expanduser().resolve()
    if not db_path.is_file():
        raise SystemExit(f"Database does not exist: {db_path}")

    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        stats = import_statements_of_organization(conn, csv_path)
        derived = None
        if not args.skip_investigation_rebuild:
            derived = create_investigation_tables(conn)
            conn.execute("ANALYZE")

    print(f"Imported {stats['source_rows']:,} source rows from {stats['source_file']}.")
    print(f"  Statement snapshots: {stats['statements']:,}")
    print(f"  Unique statement-role rows: {stats['people']:,}")
    print(f"  Exact duplicate role rows skipped: {stats['duplicate_rows_skipped']:,}")
    print(f"  Distinct committees: {stats['distinct_committees']:,}")
    print(f"  Committees with an unexpired statement: {stats['active_committees']:,}")
    if stats["matched_filers"] is not None:
        print(f"  Committees matched to transaction filers: {stats['matched_filers']:,}")
    print(f"  Effective-time coverage: {stats['coverage_start']} to {stats['coverage_end']}")
    if stats["expiration_before_effective"]:
        print(
            "  Preserved source records with expiration before effective time: "
            f"{stats['expiration_before_effective']:,}"
        )
    if derived is not None:
        print(
            "Rebuilt derived committee-person data: "
            f"{derived['filing_person_relationships']:,} relationships."
        )


if __name__ == "__main__":
    main()
