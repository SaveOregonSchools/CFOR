# queries/filer_money_flow_summary.py

from contextlib import closing
from typing import Iterable, List, Tuple

from cfor.common import (
    connect_ro,
    html_escape,
    parse_id_list,
    transaction_source,
)
from cfor.queries._limits import row_limit

META = {
    "key": "filer_money_flow_summary",
    "name": "Filer Money Flow Summary",
    "description": "Enter one or more filer IDs, choose money in or money out, and summarize totals by contributor/payee.",
    "supports_record_scope": True,
}

HEADERS = [
    "filer_id", "filer", "contributor_payee", "transaction_direction",
    "transaction_count", "total_amount"
]
META["headers"] = HEADERS

DIRECTIONS = [
    ("money_in", "Money in"),
    ("money_out", "Money out"),
    ("", "Any"),
]

def fmt_int(v):
    try:
        return f"{int(v):,}"
    except Exception:
        return v

def fmt_money(v):
    try:
        return f"{float(v):,.2f}"
    except Exception:
        return v

def _select_options(values, selected):
    out = []
    for value, label in values:
        sel = " selected" if str(value) == str(selected or "") else ""
        out.append(f'<option value="{html_escape(value)}"{sel}>{html_escape(label)}</option>')
    return "\n".join(out)

def render_fields(form) -> str:
    f = form or {}
    return f"""
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <div style="flex:1 1 320px;">
        <label for="filer_ids"><b>Filer ID(s)</b></label><br>
        <textarea id="filer_ids" name="filer_ids" rows="3">{html_escape(f.get("filer_ids", ""))}</textarea>
      </div>

      <label><b>Direction</b><br>
        <select name="direction">{_select_options(DIRECTIONS, f.get("direction", "money_in"))}</select>
      </label>

      <label>Start date<br>
        <input type="date" name="start_date" value="{html_escape(f.get("start_date", ""))}">
      </label>

      <label>End date<br>
        <input type="date" name="end_date" value="{html_escape(f.get("end_date", ""))}">
      </label>

      <label>Min amount<br>
        <input type="number" step="0.01" name="min_amount" value="{html_escape(f.get("min_amount", ""))}" style="width:130px;">
      </label>

      <label>Max rows<br>
        <input type="number" name="max_rows" value="{html_escape(f.get("max_rows", "5000"))}" min="1" max="100000" style="width:110px;">
      </label>
    </div>
    """

def _to_float(v):
    try:
        return float(v) if str(v).strip() else None
    except Exception:
        return None

def _iter_rows(form, limit=None) -> Iterable[Tuple]:
    f = form or {}
    source = transaction_source(f)
    clauses = []
    params = []

    filer_ids = parse_id_list(f.get("filer_ids", ""))
    if filer_ids:
        placeholders = ",".join("?" for _ in filer_ids)
        clauses.append(f"FILER_ID IN ({placeholders})")
        params.extend(filer_ids)
    else:
        return

    direction = (f.get("direction") or "").strip()
    if direction:
        clauses.append("transaction_direction = ?")
        params.append(direction)

    start_date = (f.get("start_date") or "").strip()
    if start_date:
        clauses.append("tran_date_iso >= ?")
        params.append(start_date)

    end_date = (f.get("end_date") or "").strip()
    if end_date:
        clauses.append("tran_date_iso <= ?")
        params.append(end_date)

    min_amount = _to_float(f.get("min_amount", ""))
    if min_amount is not None:
        clauses.append("amount_num >= ?")
        params.append(min_amount)

    where_sql = "WHERE " + " AND ".join(clauses)

    sql = f"""
    SELECT
        FILER_ID AS filer_id,
        FILER AS filer,
        CONTRIBUTOR_PAYEE AS contributor_payee,
        transaction_direction,
        COUNT(*) AS transaction_count,
        SUM(amount_num) AS total_amount
    FROM {source}
    {where_sql}
    GROUP BY
        FILER_ID,
        FILER,
        CONTRIBUTOR_PAYEE,
        transaction_direction
    ORDER BY total_amount DESC
    LIMIT ?
    """

    params.append(row_limit(f, limit, maximum=100000, zero_as_default=False))
    with closing(connect_ro()) as conn:
        for row in conn.execute(sql, params):
            yield (*row[:4], fmt_int(row[4]), fmt_money(row[5]))


def _query(form, limit=None) -> List[Tuple]:
    return list(_iter_rows(form, limit))


def run(form):
    return HEADERS, _query(form)


def preview(form, limit):
    return HEADERS, _query(form, limit)


def export_rows(form) -> Iterable[Tuple]:
    return _iter_rows(form)
