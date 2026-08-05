# queries/filer_summary.py
# Quick filer-level summary using the helper filers table.

from typing import Iterable, List, Tuple
from cfor.common import connect_ro, normalize_search_text, parse_id_list, html_escape

META = {
    "key": "filer_summary",
    "name": "Filer Summary",
    "description": "Look up filer-level transaction counts and total money in/out from the filers helper table.",
}

HEADERS = [
    "filer_id",
    "filer",
    "transaction_count",
    "first_tran_date",
    "last_tran_date",
    "total_money_in",
    "total_money_out",
    "net_money_in_minus_out",
]
META["headers"] = HEADERS

def fmt_int(value):
    if value is None:
        return value
    try:
        return f"{int(value):,}"
    except Exception:
        return value

def fmt_money(value):
    if value is None:
        return value
    try:
        return f"{float(value):,.2f}"
    except Exception:
        return value

def render_fields(form) -> str:
    f = form or {}
    filer_ids = html_escape(f.get("filer_ids", ""))
    filer_name = html_escape(f.get("filer_name", ""))
    min_count = html_escape(f.get("min_count", ""))
    max_rows = html_escape(f.get("max_rows", "5000"))

    return f"""
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <div style="flex:1 1 320px;">
        <label><b>Filer ID(s)</b></label><br>
        <textarea name="filer_ids" rows="3" placeholder="20410, 19763, 19050">{filer_ids}</textarea>
      </div>
      <label style="flex:1 1 320px;">Filer name contains<br>
        <input type="text" name="filer_name" value="{filer_name}" style="width:100%;">
      </label>
      <label>Min transaction count<br>
        <input type="number" name="min_count" value="{min_count}" style="width:130px;">
      </label>
      <label>Max rows<br>
        <input type="number" name="max_rows" value="{max_rows}" min="1" max="100000" style="width:110px;">
      </label>
    </div>
    """

def _to_int(value, default=None):
    try:
        if value is None or str(value).strip() == "":
            return default
        return int(value)
    except Exception:
        return default

def _query(form) -> List[Tuple]:
    f = form or {}
    clauses = []
    params: List = []

    ids = parse_id_list(f.get("filer_ids", ""))
    if ids:
        placeholders = ",".join("?" for _ in ids)
        clauses.append(f"filer_id IN ({placeholders})")
        params.extend(ids)

    name = normalize_search_text(f.get("filer_name", ""))
    if name:
        clauses.append("filer_norm LIKE ?")
        params.append(f"%{name}%")

    min_count = _to_int(f.get("min_count"))
    if min_count is not None:
        clauses.append("transaction_count >= ?")
        params.append(min_count)

    max_rows = _to_int(f.get("max_rows"), 5000) or 5000
    max_rows = max(1, min(max_rows, 100000))

    where_sql = "WHERE " + " AND ".join(clauses) if clauses else ""

    sql = f"""
    SELECT
        filer_id,
        filer,
        transaction_count,
        first_tran_date,
        last_tran_date,
        ROUND(total_money_in, 2) AS total_money_in,
        ROUND(total_money_out, 2) AS total_money_out,
        ROUND(COALESCE(total_money_in, 0) - COALESCE(total_money_out, 0), 2) AS net_money_in_minus_out
    FROM filers
    {where_sql}
    ORDER BY transaction_count DESC, filer
    LIMIT ?
    """

    params.append(max_rows)

    conn = connect_ro()
    rows = conn.execute(sql, params).fetchall()

    formatted = []
    for r in rows:
        r = list(r)

        # transaction_count
        r[2] = fmt_int(r[2])

        # money columns
        r[5] = fmt_money(r[5])
        r[6] = fmt_money(r[6])
        r[7] = fmt_money(r[7])

        formatted.append(tuple(r))

    return formatted

def run(form):
    return HEADERS, _query(form)

def export_rows(form) -> Iterable[Tuple]:
    return _query(form)
