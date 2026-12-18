"""Possible later reversals of reported cash activity between committees.

The Oregon Campaign Finance Manual (January 2025, pp. 47–48, 51) describes
these two subtypes. The export gives an associated subtype, not an original
payment ID. A replacement check or a separate equal payment may also fit.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
import sqlite3
from threading import Lock

from cfor.common import ReadOnlyConnection


_COLUMNS = {"tran_id", "filer_id", "contributor_payee_committee_id", "subtype",
            "tran_date_iso", "amount_num"}
_lock = Lock()
_cache = None


def _cents(value):
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    if not amount.is_finite():
        return None
    return (amount * 100).to_integral_value(rounding=ROUND_HALF_UP)


def _build(conn):
    columns = {r[1].lower() for r in conn.execute("PRAGMA main.table_info(transactions)")}
    if not _COLUMNS.issubset(columns):
        return {}

    # Start with the two uncommon subtypes. The filer and date index limits
    # the search even when the caller has thousands of cash transaction IDs.
    # The SQL amount range is only a prefilter. Match cents like cash_ledger.
    rows = conn.execute("""
        SELECT t.TRAN_ID, t.amount_num, t.tran_date_iso,
               r.TRAN_ID, r.amount_num, r.tran_date_iso
        FROM main.transactions r
        JOIN main.transactions t
          ON t.FILER_ID = r.FILER_ID
         AND t.CONTRIBUTOR_PAYEE_COMMITTEE_ID = r.CONTRIBUTOR_PAYEE_COMMITTEE_ID
         AND t.tran_date_iso BETWEEN date(r.tran_date_iso, '-180 days') AND r.tran_date_iso
         AND t.SUBTYPE = CASE WHEN r.SUBTYPE = 'Lost or Returned Check'
                              THEN 'Cash Expenditure' ELSE 'Cash Contribution' END
         AND t.amount_num BETWEEN r.amount_num - 0.011 AND r.amount_num + 0.011
        WHERE r.SUBTYPE IN ('Lost or Returned Check', 'Return or Refund of Contribution')
          AND TRIM(r.FILER_ID) <> '' AND TRIM(r.CONTRIBUTOR_PAYEE_COMMITTEE_ID) <> ''
          AND r.CONTRIBUTOR_PAYEE_COMMITTEE_ID <> r.FILER_ID
          AND TRIM(t.TRAN_ID) <> '' AND TRIM(r.TRAN_ID) <> '' AND t.TRAN_ID <> r.TRAN_ID
          AND t.amount_num > 0 AND r.amount_num > 0
    """)
    matches = defaultdict(dict)
    for tid, amount, day, rid, value, later in rows:
        try:
            date.fromisoformat(day)
            date.fromisoformat(later)
        except (TypeError, ValueError):
            continue
        cents = _cents(amount)
        if cents and cents > 0 and cents == _cents(value):
            matches[str(tid)][str(rid)] = later
    return {tid: sorted(reports, key=lambda rid: (reports[rid], rid))
            for tid, reports in matches.items()}


def _index(conn):
    """Keep one index for the installed immutable release, never for mutable fixtures."""
    global _cache
    if not isinstance(conn, ReadOnlyConnection):
        return _build(conn)
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    if not path:
        return _build(conn)
    stat = Path(path).stat()
    key = (path, stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
    with _lock:
        if _cache is None or _cache[0] != key:
            _cache = key, _build(conn)
        return _cache[1]


def possible_reversals(conn: sqlite3.Connection, tx_ids: list[str]) -> dict[str, list[str]]:
    """Return all same-filer candidates zero to 180 days after each cash report.

    Both directions require the same counterparty ID and amount in cents.
    A reversal can match several reports. Never subtract it or treat it as a
    verified link. Missing IDs in the result have no match or lack coverage.
    """
    if not tx_ids:
        return {}
    index = _index(conn)
    return {tid: index[tid].copy() for tid in map(str, tx_ids) if tid in index}
