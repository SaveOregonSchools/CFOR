"""Search Oregon campaign-finance penalty notices."""

from __future__ import annotations

import sqlite3
from typing import Iterable, List, Tuple

from cfor.common import connect_ro, html_escape, normalize_search_text, parse_id_list


META = {
    "key": "penalty_notices",
    "name": "Campaign Finance Penalty Notices",
    "description": (
        "Search Oregon final-order penalty cases for late and/or insufficient "
        "transaction filings from January 2023 forward. Status matters: a notice "
        "may have been paid, waived, closed with no violation, or referred to collections."
    ),
}

HEADERS = [
    "case_number",
    "filer_name",
    "filer_id",
    "violation",
    "penalty_amount",
    "status",
    "final_order_date",
    "violation_month",
    "violation_year",
    "transaction_count",
    "first_transaction_date",
    "last_transaction_date",
]
META["headers"] = HEADERS


VIOLATIONS = ["", "Late", "Insufficient", "Late and Insufficient"]
STATUSES = [
    "",
    "Case Closed - Payment Received",
    "Case Closed - Penalty Waived/Mitigation",
    "Case Closed - Under Penalty Threshold",
    "Case Closed - No Violation",
    "Final Order Issued - Penalty Assessed",
    "Referred to Collections",
]


def _options(values: list[str], selected: str, any_label: str = "(Any)") -> str:
    rendered = []
    for value in values:
        label = value or any_label
        selected_attr = " selected" if value == selected else ""
        rendered.append(
            f'<option value="{html_escape(value)}"{selected_attr}>'
            f"{html_escape(label)}</option>"
        )
    return "\n".join(rendered)


def _status_summary() -> str:
    conn = None
    try:
        conn = connect_ro()
        row = conn.execute(
            """
            SELECT source_filename, imported_at, source_row_count,
                   coverage_start, coverage_end
            FROM cfor_data_imports
            WHERE dataset_name = 'oregon_campaign_finance_penalty_notices'
            """
        ).fetchone()
        if row:
            return (
                f"{int(row[2]):,} notices from {row[0]}, imported "
                f"{str(row[1]).replace('T', ' ').replace('Z', ' UTC')}; "
                f"final orders {row[3]} through {row[4]}."
            )
    except sqlite3.Error:
        pass
    finally:
        if conn is not None:
            conn.close()
    return (
        "Penalty data has not been imported. Run "
        ".venv\\Scripts\\python scripts\\import_penalty_notices.py first."
    )


def render_fields(form) -> str:
    f = form or {}
    return f"""
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap; align-items:end;">
      <label style="flex:1 1 260px;"><b>Filer name contains</b><br>
        <input type="text" name="filer_name" value="{html_escape(f.get('filer_name', ''))}" style="width:100%;">
      </label>
      <label style="flex:1 1 220px;">Filer ID(s)<br>
        <input type="text" name="filer_ids" value="{html_escape(f.get('filer_ids', ''))}" placeholder="20410, 19763" style="width:100%;">
      </label>
      <label>Violation<br>
        <select name="violation">{_options(VIOLATIONS, f.get('violation', ''))}</select>
      </label>
      <label style="flex:1 1 280px;">Case status<br>
        <select name="status" style="width:100%;">{_options(STATUSES, f.get('status', ''))}</select>
      </label>
    </div>

    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap; align-items:end;">
      <label>Final order from<br><input type="date" name="start_date" value="{html_escape(f.get('start_date', ''))}"></label>
      <label>Final order through<br><input type="date" name="end_date" value="{html_escape(f.get('end_date', ''))}"></label>
      <label>Violation year<br><input type="number" name="violation_year" value="{html_escape(f.get('violation_year', ''))}" min="2023" max="2100" style="width:110px;"></label>
      <label>Minimum penalty<br><input type="number" name="min_penalty" value="{html_escape(f.get('min_penalty', ''))}" min="0" step="0.01" style="width:130px;"></label>
      <label>Maximum penalty<br><input type="number" name="max_penalty" value="{html_escape(f.get('max_penalty', ''))}" min="0" step="0.01" style="width:130px;"></label>
      <label>Maximum rows<br><input type="number" name="max_rows" value="{html_escape(f.get('max_rows', '2000'))}" min="1" max="10000" style="width:110px;"></label>
    </div>

    <p class="hint"><b>Import status:</b> {html_escape(_status_summary())}</p>
    <p class="hint">
      These records are enforcement context, not a CFOR determination. Read the
      status column before drawing conclusions; "No Violation" and waived cases
      remain in Oregon's historical dataset.
    </p>
    """


def _to_float(value: str | None) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _to_int(value: str | None, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value or default)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, min(parsed, maximum))


def _ensure_table(conn: sqlite3.Connection) -> None:
    exists = conn.execute(
        """
        SELECT 1 FROM sqlite_master
        WHERE type = 'table' AND name = 'campaign_finance_penalties'
        """
    ).fetchone()
    if not exists:
        raise RuntimeError(
            "Penalty data is not available. Run "
            ".venv\\Scripts\\python scripts\\import_penalty_notices.py and try again."
        )


def _iter_rows(form, limit=None) -> Iterable[Tuple]:
    f = form or {}
    clauses: list[str] = []
    params: list[object] = []

    filer_name = normalize_search_text(f.get("filer_name", ""))
    if filer_name:
        clauses.append("""(
            EXISTS (SELECT 1 FROM filers AS f
                    WHERE f.filer_id = p.filer_id AND f.filer_norm LIKE ?)
            OR LOWER(p.filer_name) LIKE ?
        )""")
        params.extend([f"%{filer_name}%", f"%{(f.get('filer_name') or '').strip().lower()}%"])

    filer_ids = parse_id_list(f.get("filer_ids", ""))
    if filer_ids:
        clauses.append(f"p.filer_id IN ({','.join('?' for _ in filer_ids)})")
        params.extend(filer_ids)

    for field in ("violation", "status"):
        value = (f.get(field) or "").strip()
        if value:
            clauses.append(f"p.{field} = ?")
            params.append(value)

    start_date = (f.get("start_date") or "").strip()
    end_date = (f.get("end_date") or "").strip()
    if start_date:
        clauses.append("p.final_order_date >= ?")
        params.append(start_date)
    if end_date:
        clauses.append("p.final_order_date <= ?")
        params.append(end_date)

    violation_year = (f.get("violation_year") or "").strip()
    if violation_year.isdigit():
        clauses.append("p.violation_year = ?")
        params.append(int(violation_year))

    min_penalty = _to_float(f.get("min_penalty"))
    max_penalty = _to_float(f.get("max_penalty"))
    if min_penalty is not None:
        clauses.append("p.penalty_amount >= ?")
        params.append(min_penalty)
    if max_penalty is not None:
        clauses.append("p.penalty_amount <= ?")
        params.append(max_penalty)

    max_rows = _to_int(f.get("max_rows"), 2000, 1, 10000)
    where_sql = "WHERE " + " AND ".join(clauses) if clauses else ""
    params.append(min(limit, max_rows) if limit is not None else max_rows)

    conn = connect_ro()
    try:
        _ensure_table(conn)
        # Each recorded name has its own summary row. Look up context by ID
        # without multiplying a notice when its filer has changed names.
        rows = conn.execute(
            f"""
            SELECT
                p.case_number,
                p.filer_name,
                p.filer_id,
                p.violation,
                p.penalty_amount,
                p.status,
                p.final_order_date,
                p.violation_month,
                p.violation_year,
                COALESCE((SELECT SUM(f.transaction_count) FROM filers AS f
                          WHERE f.filer_id = p.filer_id), 0),
                (SELECT MIN(f.first_tran_date) FROM filers AS f WHERE f.filer_id = p.filer_id),
                (SELECT MAX(f.last_tran_date) FROM filers AS f WHERE f.filer_id = p.filer_id)
            FROM campaign_finance_penalties AS p
            {where_sql}
            ORDER BY p.final_order_date DESC, p.case_number DESC
            LIMIT ?
            """,
            params,
        )
        for row in rows:
            yield (*row[:4], f"{float(row[4]):,.2f}", *row[5:])
    finally:
        conn.close()


def _query(form, limit=None) -> List[Tuple]:
    return list(_iter_rows(form, limit))


def preview(form, limit):
    return HEADERS, _query(form, limit)


def run(form):
    return HEADERS, _query(form)


def export_rows(form) -> Iterable[Tuple]:
    return _iter_rows(form)
