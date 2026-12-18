#!/usr/bin/env python3
"""Build CFOR's derived committee-money investigation tables."""

from __future__ import annotations

import argparse
import sqlite3
import time
from pathlib import Path

from cfor.investigation_schema import (
    create_investigation_tables,
    resolve_transaction_analysis_source,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build committee-money-flow tables without changing source transactions."
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=Path("data/oregon_cf.db"),
        help="SQLite database path (default: data/oregon_cf.db)",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    db_path = args.db.expanduser().resolve()
    if not db_path.is_file():
        raise SystemExit(f"Database does not exist: {db_path}")

    started = time.time()
    print(f"Opening database: {db_path}")
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA cache_size=-200000")

        try:
            transaction_source = resolve_transaction_analysis_source(conn)
        except RuntimeError as exc:
            raise SystemExit(str(exc)) from exc
        source_kind = conn.execute(
            "SELECT type FROM sqlite_master WHERE name = ?",
            (transaction_source,),
        ).fetchone()[0]

        print(
            "Building canonical committee-money data from "
            f"{transaction_source} ({source_kind})..."
        )
        counts = create_investigation_tables(conn)
        conn.execute("ANALYZE")

    for label, count in counts.items():
        print(f"  {label.replace('_', ' ').title()}: {count:,}")
    print(f"Completed in {time.time() - started:,.1f} seconds.")


if __name__ == "__main__":
    main()
