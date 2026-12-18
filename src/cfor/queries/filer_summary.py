# queries/filer_summary.py
# Quick filer-level summary using the helper filers table.

from contextlib import closing
from typing import Iterable, List, Tuple

from cfor.common import connect_ro, normalize_search_text, parse_id_list, html_escape
from cfor.queries._limits import row_limit

META = {
    "key": "filer_summary",
    "name": "Filer Summary",
    "description": "Review transaction counts, receipts and spending for each recorded name and filer ID. A single ID can have several names.",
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
        <label for="filer_ids"><b>Filer ID(s)</b></label><br>
        <textarea id="filer_ids" name="filer_ids" rows="3" placeholder="20410, 19763, 19050">{filer_ids}</textarea>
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

def _iter_rows(form, limit=None) -> Iterable[Tuple]:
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

    params.append(row_limit(f, limit, maximum=100000))
    with closing(connect_ro()) as conn:
        for row in conn.execute(sql, params):
            yield (*row[:2], fmt_int(row[2]), *row[3:5], *map(fmt_money, row[5:]))


def _query(form, limit=None) -> List[Tuple]:
    return list(_iter_rows(form, limit))


def run(form):
    return HEADERS, _query(form)


def preview(form, limit):
    return HEADERS, _query(form, limit)


def export_rows(form) -> Iterable[Tuple]:
    return _iter_rows(form)
