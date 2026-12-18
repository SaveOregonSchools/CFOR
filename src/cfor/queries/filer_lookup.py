# queries/filer_lookup.py
# Simple lookup to find filer_id values by filer name.

from contextlib import closing
from typing import Iterable, List, Tuple

from cfor.common import connect_ro, normalize_search_text, html_escape
from cfor.queries._limits import row_limit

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
      Search ignores capitalization and most punctuation. A filer ID may appear under several recorded names.
    </div>
    """

def _like_pattern(search_text: str, search_type: str) -> str:
    if search_type == "starts_with":
        return f"{search_text}%"
    if search_type == "ends_with":
        return f"%{search_text}"
    if search_type == "exact":
        return search_text
    return f"%{search_text}%"

def _iter_rows(form, limit=None) -> Iterable[Tuple]:
    f = form or {}

    search_text = normalize_search_text(f.get("filer_name", ""))
    search_type = f.get("search_type", "contains")

    if not search_text:
        return

    if search_type == "exact":
        where_sql = "filer_norm = ?"
    else:
        where_sql = "filer_norm LIKE ?"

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

    max_rows = row_limit(f, limit, maximum=100000, zero_as_default=False)
    params = [_like_pattern(search_text, search_type), exact, starts, max_rows]

    with closing(connect_ro()) as conn:
        for row in conn.execute(sql, params):
            yield (*row[:2], fmt_int(row[2]), *row[3:5], fmt_money(row[5]), fmt_money(row[6]))


def _query(form, limit=None) -> List[Tuple]:
    return list(_iter_rows(form, limit))


def run(form):
    return HEADERS, _query(form)


def preview(form, limit):
    return HEADERS, _query(form, limit)


def export_rows(form) -> Iterable[Tuple]:
    return _iter_rows(form)
