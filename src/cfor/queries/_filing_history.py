"""Shared current-record and original-filing scope for the two review modules."""

from __future__ import annotations

import sqlite3


def current_cte(conn: sqlite3.Connection, options: dict) -> tuple[str, list]:
    """Scope by current transaction date, never by the date of a prior version."""
    ids = options["filer_ids"]
    params = list(ids)
    selected = f"FILER_ID IN ({','.join('?' for _ in ids)})"
    if _has_history(conn):
        # The builder ranks the entire chain and checks completion/deletion.
        current = f"SELECT * FROM transactions WHERE {selected}"
    else:
        # Legacy exports may have every version in a single relation. Ranking
        # before filtering prevents reviving an earlier or deleted version.
        current = f"""
            SELECT * FROM (
                SELECT t.*, ROW_NUMBER() OVER (
                    PARTITION BY FILER_ID, COALESCE(
                        NULLIF(TRIM(ORIGINAL_ID), ''), NULLIF(TRIM(TRAN_ID), ''),
                        'source-line-' || source_line_number
                    )
                    ORDER BY CAST(TRAN_ID AS INTEGER) DESC,
                             filed_date_iso DESC, source_line_number DESC
                ) AS review_rank
                FROM transactions t WHERE {selected}
            )
            WHERE review_rank = 1
              AND LOWER(TRIM(COALESCE(TRAN_STATUS, ''))) <> 'deleted'
        """
    for name, operator in (("start_date", ">="), ("end_date", "<=")):
        if options.get(name):
            current += f" AND tran_date_iso {operator} ?"
            params.append(options[name])
    return f"WITH current_rows AS ({current})", params


def _has_history(conn: sqlite3.Connection) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name = 'transactions_all'"
    ).fetchone())


def original_join(conn: sqlite3.Connection) -> str:
    """Use an explicit same-filer original, never an inferred previous ID."""
    modern = _has_history(conn)
    source = "transactions_all" if modern else "transactions"
    complete = "AND p.is_complete = 1 AND p.is_deleted = 0" if modern else ""
    return f"""
        LEFT JOIN {source} p
          ON p.TRAN_ID = CASE WHEN t.TRAN_STATUS = 'Amended' THEN t.ORIGINAL_ID END
         AND p.FILER_ID = t.FILER_ID
         AND p.TRAN_STATUS = 'Original'
         AND p.TRAN_ID <> t.TRAN_ID
         {complete}
    """


def filing_cte(conn: sqlite3.Connection, options: dict) -> tuple[str, list]:
    """Pair the dates from the same filing. Unverified amendments are distinct."""
    cte, params = current_cte(conn, options)
    return cte + f""",
        filings AS (
            SELECT t.*,
                   p.TRAN_ID AS prior_id,
                   p.tran_date_iso AS prior_date,
                   CASE WHEN p.TRAN_ID IS NULL THEN t.filed_date_iso
                        ELSE p.filed_date_iso END AS report_filed,
                   CASE WHEN p.TRAN_ID IS NULL THEN t.due_date_iso
                        ELSE p.due_date_iso END AS report_due,
                   CASE WHEN p.TRAN_ID IS NULL THEN t.TRAN_ID
                        ELSE p.TRAN_ID || ',' || t.TRAN_ID END AS evidence_ids,
                   CASE WHEN p.TRAN_ID IS NOT NULL OR t.TRAN_STATUS = 'Original'
                        THEN 1 ELSE 0 END AS original_known
            FROM current_rows t
            {original_join(conn)}
        ),
        timing AS (
            SELECT *, JULIANDAY(report_filed) - JULIANDAY(report_due) AS delay_days
            FROM filings
        )
    """, params


def timing_description(row: sqlite3.Row) -> str:
    if row["prior_id"]:
        return (
            f"Original {row['prior_id']} dated {row['prior_date']} was later amended "
            f"by {row['TRAN_ID']}. The dates below refer to the original."
        )
    if not row["original_known"]:
        return (
            f"Version {row['TRAN_ID']} ({row['TRAN_STATUS'] or 'status unavailable'}) "
            "has no verified original. Its dates cannot establish initial filing timing."
        )
    return f"Original {row['TRAN_ID']} is dated {row['tran_date_iso']}."
