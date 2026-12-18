"""Keep small read-only coverage summaries for each database and worker."""

import sqlite3
from contextlib import closing
from functools import lru_cache
from pathlib import Path

from cfor.common import connect_ro, current_db_path


def _signature():
    path = Path(current_db_path())
    stat = path.stat()
    return path, stat.st_ino, stat.st_size, stat.st_mtime_ns


def _row(conn, sql):
    try:
        return conn.execute(sql).fetchone()
    except sqlite3.OperationalError as exc:
        # Some imports and tables are optional on older installations.
        if "no such table" in str(exc) or "no such column" in str(exc):
            return None
        raise


@lru_cache(maxsize=1)
def _coverage(signature):
    # A combined MIN/MAX scans the entire visibility index and then the table.
    # Two ordered seeks use idx_tran_date while retaining the default view.
    with closing(connect_ro()) as conn:
        dates = _row(conn, """
            SELECT
                (SELECT tran_date_iso FROM transactions WHERE tran_date_iso IS NOT NULL
                 ORDER BY tran_date_iso ASC LIMIT 1),
                (SELECT tran_date_iso FROM transactions WHERE tran_date_iso IS NOT NULL
                 ORDER BY tran_date_iso DESC LIMIT 1)
        """)
        penalties = _row(conn, """
            SELECT COUNT(*), MIN(final_order_date), MAX(final_order_date)
            FROM campaign_finance_penalties
        """)
        statements = _row(conn, """
            SELECT source_row_count, coverage_start, coverage_end, imported_at
            FROM cfor_data_imports WHERE dataset_name = 'oregon_statements_of_organization'
        """)
        source = _row(conn, "SELECT COUNT(*), SUM(valid_rows) FROM source_file_manifest")
        return dict(dates=dates, penalties=penalties, statements=statements, source=source)


@lru_cache(maxsize=1)
def _counts(signature):
    tables = (
        "transactions", "transactions_non_deleted", "transactions_all",
        "filers", "entities", "committee_money_edges", "committee_statements",
    )
    with closing(connect_ro()) as conn:
        counts = {
            name: row[0] for name in tables
            if (row := _row(conn, f"SELECT COUNT(*) FROM {name}"))
        }
        distinct = _row(conn, "SELECT COUNT(DISTINCT filer_id) FROM filers")
        if distinct:
            counts["filer_ids"] = distinct[0]
        return counts


def statistics(*, detailed=False):
    try:
        signature = _signature()
        data = dict(_coverage(signature))
        if detailed:
            data["counts"] = _counts(signature)
            data["size"] = signature[2]
        return data
    except (OSError, sqlite3.Error):
        # Do not prevent the user from opening the directory or their cases.
        return {"unavailable": True, "counts": {}}
