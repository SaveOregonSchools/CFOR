# queries/filer_lookup.py
# Simple lookup to find filer_id values by filer name.

from typing import Iterable, List, Tuple
from cfor.common import connect_ro, normalize_search_text, html_escape

META = {
    "key": "filer_lookup",
    "name": "Filer Lookup by Name",
    "description": (
        "Find filer IDs by searching the filer name. Supports contains, starts with, "
        "exact match, and ends with searches."
    ),
}

HEADERS = [
    "filer_id",
    "filer",
    "transaction_count",
    "first_tran_date",
    "last_tran_date",
    "total_money_in",
    "total_money_out",
]

META["headers"] = HEADERS

SEARCH_TYPES = [
    ("contains", "Contains"),
    ("starts_with", "Starts with"),
    ("ends_with", "Ends with"),
    ("exact", "Exact match"),
]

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

def _select_options(values, selected):
    out = []
    for value, label in values:
        sel = " selected" if value == selected else ""
        out.append(f'<option value="{html_escape(value)}"{sel}>{html_escape(label)}</option>')
    return "\n".join(out)

def render_fields(form) -> str:
    f = form or {}
    filer_name = html_escape(f.get("filer_name", ""))
    search_type = f.get("search_type", "contains")
    max_rows = html_escape(f.get("max_rows", "5000"))

    return f"""
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap; align-items:end;">
      <label style="flex:1 1 420px;">
        <b>Filer name</b><br>
        <input type="text" name="filer_name" value="{filer_name}" style="width:100%;" placeholder="Example: Friends of Ben Bowman">
      </label>

      <label>
        <b>Search type</b><br>
        <select name="search_type" style="min-width:160px;">
          {_select_options(SEARCH_TYPES, search_type)}
        </select>
      </label>

      <label>
        <b>Max rows</b><br>
        <input type="number" name="max_rows" value="{max_rows}" min="1" max="100000" style="width:110px;">
      </label>
    </div>

    <div class="hint">
      Search uses the normalized filer name from the <code>filers</code> table, so capitalization and most punctuation do not matter.
    </div>
    """

def _to_int(value, default=5000):
    try:
        if value is None or str(value).strip() == "":
            return default
        return int(value)
    except Exception:
        return default

def _like_pattern(search_text: str, search_type: str) -> str:
    if search_type == "starts_with":
        return f"{search_text}%"
    if search_type == "ends_with":
        return f"%{search_text}"
    if search_type == "exact":
        return search_text
    return f"%{search_text}%"

def _query(form) -> List[Tuple]:
    f = form or {}

    search_text = normalize_search_text(f.get("filer_name", ""))
    search_type = f.get("search_type", "contains")

    max_rows = _to_int(f.get("max_rows"), 5000)
    max_rows = max(1, min(max_rows, 100000))

    if not search_text:
        return []

    if search_type == "exact":
        where_sql = "filer_norm = ?"
    else:
        where_sql = "filer_norm LIKE ?"

    params = [_like_pattern(search_text, search_type), max_rows]

    sql = f"""
    SELECT
        filer_id,
        filer,
        transaction_count,
        first_tran_date,
        last_tran_date,
        ROUND(total_money_in, 2) AS total_money_in,
        ROUND(total_money_out, 2) AS total_money_out
    FROM filers
    WHERE {where_sql}
    ORDER BY
        CASE
            WHEN filer_norm = ? THEN 0
            WHEN filer_norm LIKE ? THEN 1
            ELSE 2
        END,
        transaction_count DESC,
        filer
    LIMIT ?
    """

    # Extra params are for ORDER BY ranking.
    exact = search_text
    starts = f"{search_text}%"

    params = [_like_pattern(search_text, search_type), exact, starts, max_rows]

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

        formatted.append(tuple(r))

    return formatted

def run(form):
    return HEADERS, _query(form)

def export_rows(form) -> Iterable[Tuple]:
    return _query(form)
