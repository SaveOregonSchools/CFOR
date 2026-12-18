"""Compare versions while counting each chain across the full source history."""

from contextlib import closing
from datetime import date
from typing import Iterable, List, Tuple

from cfor.common import connect_ro, html_escape, parse_id_list, transaction_source
from cfor.queries._limits import row_limit
from cfor.queries._transaction_search import (
    TRANSACTION_COLUMNS,
    TRANSACTION_HEADERS,
    add_contributor_filter,
    format_money,
)


SUBTYPES = ["","Cash Contribution","Cash Expenditure","In-Kind Contribution","Personal Expenditure for Reimbursement","Miscellaneous Other Receipt","Miscellaneous Other Disbursement","Items Sold at Fair Market Value","Account Payable","Return or Refund of Contribution","Refunds and Rebates","Loan Received (Non-Exempt)","Loan Payment (Non-Exempt)","Cash Balance Adjustment"]


def _select_options(values, selected):
    out = []
    for item in values:
        if isinstance(item, tuple):
            value, label = item
        else:
            value, label = item, item if item else "(Any)"
        sel = " selected" if str(value) == str(selected or "") else ""
        out.append(f'<option value="{html_escape(str(value))}"{sel}>{html_escape(str(label))}</option>')
    return "\n".join(out)


META = {
    "key": "amended_transaction_chains",
    "name": "Changed / Amended Transaction Chains",
    "description": "Find transactions where more than one row shares the same ORIGINAL_ID, returning the full chain together.",
    "supports_record_scope": True,
    "default_record_scope": "all",
    "record_scope_hint": "Full source history is the default here so every version in each changed chain is visible.",
}
HEADERS = ["chain_row_count"] + TRANSACTION_HEADERS
META["headers"] = HEADERS


def render_fields(form) -> str:
    f = form or {}
    original_ids = html_escape(f.get("original_ids", ""))
    filer_ids = html_escape(f.get("filer_ids", ""))
    contributor = html_escape(f.get("contributor_payee", ""))
    start_date = html_escape(f.get("start_date", ""))
    end_date = html_escape(f.get("end_date", ""))
    max_rows = html_escape(f.get("max_rows", "5000"))

    return f"""
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <div style="flex:1 1 260px;"><label for="original_ids"><b>Original ID(s)</b></label><br><textarea id="original_ids" name="original_ids" rows="2" placeholder="Optional">{original_ids}</textarea></div>
      <div style="flex:1 1 260px;"><label for="filer_ids"><b>Filer ID(s)</b></label><br><textarea id="filer_ids" name="filer_ids" rows="2" placeholder="20410, 19763, 19050">{filer_ids}</textarea></div>
      <label style="flex:1 1 260px;">Contributor/payee contains<br><input type="text" name="contributor_payee" value="{contributor}" style="width:100%;"></label>
      <label>Max rows<br><input type="number" name="max_rows" value="{max_rows}" min="1" max="1048000" style="width:110px;"></label>
    </div>

    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <label>Start date<br><input type="date" name="start_date" value="{start_date}"></label>
      <label>End date<br><input type="date" name="end_date" value="{end_date}"></label>
      <label>Subtype<br><select name="subtype" style="min-width:240px;">{_select_options(SUBTYPES, f.get("subtype", ""))}</select></label>
    </div>
    """


def _short_date_range(start, end):
    # A quarter or less is generally cheaper to probe through the date index.
    # This choice only changes the plan. SQL still compares the original bounds.
    if not start or not end:
        return False
    try:
        return (date.fromisoformat(end) - date.fromisoformat(start)).days < 92
    except ValueError:
        return False


def _iter_rows(form, limit=None) -> Iterable[Tuple]:
    f = form or {}
    clauses = []
    params: List = []

    original_ids = parse_id_list(f.get("original_ids", ""))
    if original_ids:
        placeholders = ",".join("?" for _ in original_ids)
        clauses.append(f"t.ORIGINAL_ID IN ({placeholders})")
        params.extend(original_ids)

    filer_ids = parse_id_list(f.get("filer_ids", ""))
    if filer_ids:
        placeholders = ",".join("?" for _ in filer_ids)
        clauses.append(f"t.FILER_ID IN ({placeholders})")
        params.extend(filer_ids)

    add_contributor_filter(clauses, params, f, indexed=False)

    start_date = (f.get("start_date") or "").strip()
    end_date = (f.get("end_date") or "").strip()
    if start_date:
        clauses.append("t.tran_date_iso >= ?")
        params.append(start_date)
    if end_date:
        clauses.append("t.tran_date_iso <= ?")
        params.append(end_date)

    subtype = (f.get("subtype") or "").strip()
    if subtype:
        clauses.append("t.SUBTYPE = ?")
        params.append(subtype)

    source = transaction_source(f, default="all")
    if original_ids or filer_ids or _short_date_range(start_date, end_date):
        # Start at the matching rows, then check the ORIGINAL_ID index for a
        # second version. Only returned chains need a full count. An equality
        # probe, like the join below, includes empty IDs and never matches NULL.
        sql = f"""
            SELECT (
                SELECT COUNT(*) FROM transactions_all AS h
                WHERE h.ORIGINAL_ID = t.ORIGINAL_ID
            ) AS chain_row_count, {TRANSACTION_COLUMNS}
            FROM {source} AS t
            WHERE {" AND ".join(clauses)}
              AND EXISTS (
                  SELECT 1 FROM transactions_all AS h
                  WHERE h.ORIGINAL_ID = t.ORIGINAL_ID
                  LIMIT 1 OFFSET 1
              )
            ORDER BY t.ORIGINAL_ID, t.TRAN_ID
            LIMIT ?
        """
    else:
        # Stream groups in index order. Ordering by the grouped key lets
        # SQLite sort only within each chain and stop when LIMIT is reached.
        where_sql = "WHERE " + " AND ".join(clauses) if clauses else ""
        sql = f"""
            WITH chains AS (
                SELECT ORIGINAL_ID AS chain_id, COUNT(*) AS chain_row_count
                FROM transactions_all
                GROUP BY ORIGINAL_ID
                HAVING COUNT(*) > 1
                ORDER BY ORIGINAL_ID
            )
            SELECT chains.chain_row_count, {TRANSACTION_COLUMNS}
            FROM {source} AS t
            JOIN chains ON chains.chain_id = t.ORIGINAL_ID
            {where_sql}
            ORDER BY chains.chain_id, t.TRAN_ID
            LIMIT ?
        """

    params.append(row_limit(f, limit))
    with closing(connect_ro()) as conn:
        for row in conn.execute(sql, params):
            yield (
                f"{row[0]:,}", *row[1:10], format_money(row[10]),
                format_money(row[11]), *row[12:],
            )


def _query(form, limit=None) -> List[Tuple]:
    return list(_iter_rows(form, limit))


def run(form):
    return HEADERS, _query(form)


def preview(form, limit):
    return HEADERS, _query(form, limit)


def export_rows(form) -> Iterable[Tuple]:
    return _iter_rows(form)
