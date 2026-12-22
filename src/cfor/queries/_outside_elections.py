"""Filter recipient committees by their dated Statements of Organization."""

from __future__ import annotations

import sqlite3
from html import escape


COMMITTEE_TYPES = {
    "CC": "Candidate committee",
    "PAC": "Political action committee",
    "CPC": "Petition committee",
}


def render_election_fields(form) -> str:
    values = form or {}
    options = "".join(
        f'<option value="{code}"{" selected" if values.get("committee_type") == code else ""}>'
        f'{label}</option>'
        for code, label in COMMITTEE_TYPES.items()
    )
    return f"""
      <label>Recipient committee type<br>
        <select name="committee_type"><option value="">Any type</option>{options}</select>
      </label>
      <label>Election contains<br>
        <input type="text" name="election" value="{escape(values.get('election') or '')}"
               placeholder="2024 General">
      </label>
      <label>Office or district contains<br>
        <input type="text" name="office" value="{escape(values.get('office') or '')}"
               placeholder="State Representative">
      </label>
      <p class="hint" style="grid-column: 1 / -1">These filters use the committee statement
        in effect at the end of each transaction day. Statements without a recorded expiration
        stay open. Election and office identify candidate committees. A receipt alone cannot
        establish how the money was spent.</p>
    """


def election_filter(conn: sqlite3.Connection, form) -> tuple[str, list[str]]:
    """Return a bound predicate for transactions aliased as t, without multiplying receipts."""
    criteria = []
    params = []
    kind = (form.get("committee_type") or "").strip()
    if kind:
        if kind not in COMMITTEE_TYPES:
            raise ValueError("Choose a listed recipient committee type.")
        criteria.append("s.committee_type = ?")
        params.append(kind)
    for field, column in (("election", "election"), ("office", "office_district_position")):
        value = (form.get(field) or "").strip()
        if value:
            criteria.append(f"instr(lower(s.{column}), lower(?)) > 0")
            params.append(value)
    if not criteria:
        return "1", []

    columns = {row[1] for row in conn.execute("PRAGMA table_info(committee_statements)")}
    required = {
        "committee_id", "committee_type", "status", "statement_type", "effective_at",
        "expiration_at", "election", "office_district_position",
    }
    if not required <= columns or not conn.execute(
        "SELECT 1 FROM committee_statements LIMIT 1"
    ).fetchone():
        raise RuntimeError(
            "Statement of Organization history is unavailable. Clear the committee type, "
            "election and office filters to search receipts without that history."
        )

    # The IN prefilter lets SQLite use its filer/date index. Apply the same criteria
    # to the latest valid statement, after resolving any overlapping registrations.
    # A transaction has a date but no time. Compare the full indexed timestamps to
    # the next midnight so the old and new elections cannot both claim a change day.
    match = " AND ".join(criteria)
    return f"""(
        t.FILER_ID IN (SELECT s.committee_id FROM committee_statements s WHERE {match})
        AND (
            SELECT {match}
            FROM committee_statements s
            WHERE s.committee_id = t.FILER_ID
              AND s.status = 'Approved'
              AND s.statement_type IN ('Original', 'Amendment')
              AND s.effective_at < date(t.tran_date_iso, '+1 day')
              AND (s.expiration_at IS NULL OR s.expiration_at >= date(t.tran_date_iso, '+1 day'))
            ORDER BY s.effective_at DESC
            LIMIT 1
        )
    )""", params + params
