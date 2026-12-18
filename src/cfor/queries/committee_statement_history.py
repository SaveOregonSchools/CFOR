"""Search imported Oregon Statement of Organization history."""

from __future__ import annotations

import sqlite3
from typing import Iterable, List, Tuple

from cfor.common import connect_ro, html_escape, parse_id_list


META = {
    "key": "committee_statement_history",
    "name": "Committee Statement History",
    "description": (
        "Search approved Oregon Statement of Organization snapshots and the "
        "people, roles, elections, offices, and parties recorded on them."
    ),
}

HEADERS = [
    "committee_id",
    "committee_name",
    "committee_type",
    "statement_type",
    "effective_at",
    "expiration_at",
    "person_name",
    "role",
    "election",
    "office_district_position",
    "candidate_party",
    "status",
    "source_filename",
]
META["headers"] = HEADERS

ROLES = [
    "",
    "Treasurer",
    "Campaign Account Signer",
    "Committee Director",
    "Candidate",
    "Controlling Candidate",
    "Chief Petitioner",
    "Alternate Transaction Filer",
    "Correspondence Recipient",
]
STATEMENT_TYPES = [
    "",
    "Original",
    "Amendment",
    "Discontinuation",
    "Administrative Discontinuation",
]


def _options(values: list[str], selected: str, any_label: str = "(Any)") -> str:
    return "\n".join(
        f'<option value="{html_escape(value)}"'
        f'{" selected" if value == selected else ""}>'
        f'{html_escape(value or any_label)}</option>'
        for value in values
    )


def _status_summary() -> str:
    conn = None
    try:
        conn = connect_ro()
        row = conn.execute(
            """
            SELECT source_filename, imported_at, source_row_count,
                   coverage_start, coverage_end
            FROM cfor_data_imports
            WHERE dataset_name = 'oregon_statements_of_organization'
            """
        ).fetchone()
        if row:
            return (
                f"{int(row[2]):,} source role rows from {row[0]}, imported "
                f"{str(row[1]).replace('T', ' ').replace('Z', ' UTC')}; "
                f"effective timestamps {row[3]} through {row[4]}."
            )
    except sqlite3.Error:
        pass
    finally:
        if conn is not None:
            conn.close()
    return (
        "Statement data has not been imported. Run "
        ".venv\\Scripts\\python scripts\\import_statements_of_organization.py first."
    )


def render_fields(form) -> str:
    f = form or {}
    current_checked = " checked" if f.get("current_only") in {True, "1", "on", "true"} else ""
    return f"""
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap; align-items:end;">
      <label style="flex:1 1 230px;">Committee ID(s)<br>
        <input type="text" name="committee_ids" value="{html_escape(f.get('committee_ids', ''))}" placeholder="14935, 20795" style="width:100%;">
      </label>
      <label style="flex:1 1 280px;">Committee name contains<br>
        <input type="text" name="committee_name" value="{html_escape(f.get('committee_name', ''))}" style="width:100%;">
      </label>
      <label style="flex:1 1 240px;">Person name contains<br>
        <input type="text" name="person_name" value="{html_escape(f.get('person_name', ''))}" style="width:100%;">
      </label>
      <label>Recorded role<br>
        <select name="role">{_options(ROLES, f.get('role', ''))}</select>
      </label>
    </div>
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap; align-items:end;">
      <label>Statement type<br>
        <select name="statement_type">{_options(STATEMENT_TYPES, f.get('statement_type', ''))}</select>
      </label>
      <label>Effective from<br><input type="date" name="start_date" value="{html_escape(f.get('start_date', ''))}"></label>
      <label>Effective through<br><input type="date" name="end_date" value="{html_escape(f.get('end_date', ''))}"></label>
      <label><input type="checkbox" name="current_only" value="1"{current_checked}> Only snapshots with no recorded expiration</label>
      <label>Maximum rows<br><input type="number" name="max_rows" value="{html_escape(f.get('max_rows', '2000'))}" min="1" max="10000" style="width:110px;"></label>
    </div>
    <p class="hint"><b>Import status:</b> {html_escape(_status_summary())}</p>
    <p class="hint">
      Effective and expiration times describe approved snapshots in the supplied
      extract. They do not establish when an underlying officer, account, or
      election change occurred. Repeated names are research clues, not proof of
      common control or identity.
    </p>
    """


def _to_int(value: str | None, default: int = 2000) -> int:
    try:
        parsed = int(value or default)
    except (TypeError, ValueError):
        parsed = default
    return max(1, min(parsed, 10000))


def _ensure_table(conn: sqlite3.Connection) -> None:
    exists = conn.execute(
        """
        SELECT 1 FROM sqlite_master
        WHERE type = 'view' AND name = 'v_committee_statement_history'
        """
    ).fetchone()
    if not exists:
        raise RuntimeError(
            "Statement data is not available. Run "
            ".venv\\Scripts\\python scripts\\import_statements_of_organization.py "
            "and try again."
        )


def _iter_rows(form, limit=None) -> Iterable[Tuple]:
    f = form or {}
    clauses: list[str] = []
    params: list[object] = []

    committee_ids = parse_id_list(f.get("committee_ids", ""))
    if committee_ids:
        clauses.append(
            f"h.committee_id IN ({','.join('?' for _ in committee_ids)})"
        )
        params.extend(committee_ids)

    for field in ("committee_name", "person_name"):
        value = (f.get(field) or "").strip().lower()
        if value:
            clauses.append(f"LOWER(h.{field}) LIKE ?")
            params.append(f"%{value}%")

    for field in ("role", "statement_type"):
        value = (f.get(field) or "").strip()
        if value:
            clauses.append(f"h.{field} = ?")
            params.append(value)

    start_date = (f.get("start_date") or "").strip()
    end_date = (f.get("end_date") or "").strip()
    if start_date:
        clauses.append("DATE(h.effective_at) >= ?")
        params.append(start_date)
    if end_date:
        clauses.append("DATE(h.effective_at) <= ?")
        params.append(end_date)
    if f.get("current_only") in {True, "1", "on", "true"}:
        clauses.append("h.expiration_at IS NULL")

    max_rows = _to_int(f.get("max_rows"))
    where_sql = "WHERE " + " AND ".join(clauses) if clauses else ""
    params.append(min(limit, max_rows) if limit is not None else max_rows)

    conn = connect_ro()
    try:
        _ensure_table(conn)
        yield from conn.execute(
            f"""
            SELECT
                h.committee_id,
                h.committee_name,
                h.committee_type,
                h.statement_type,
                h.effective_at,
                h.expiration_at,
                h.person_name,
                h.role,
                h.election,
                h.office_district_position,
                h.candidate_party,
                h.status,
                h.source_filename
            FROM v_committee_statement_history AS h
            {where_sql}
            ORDER BY h.effective_at DESC, h.committee_id, h.role, h.person_name
            LIMIT ?
            """,
            params,
        )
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
