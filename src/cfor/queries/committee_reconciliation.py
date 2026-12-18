"""Conservative, symmetric reconciliation of committee cash reports."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import sqlite3

from cfor.common import connect_ro, html_escape


META = {
    "key": "committee_reconciliation",
    "name": "Committee Transaction Reconciliation",
    "description": "Compare committee cash expenditures with recipient contributions; see both reports, unmatched reports, and ambiguous candidates.",
}
HEADERS = [
    "match_status", "sender_id", "sender", "recipient_id", "recipient",
    "expenditure_transaction_id", "expenditure_date", "expenditure_amount",
    "contribution_transaction_id", "contribution_date", "contribution_amount",
    "date_difference_days", "candidate_count", "candidate_transaction_ids", "explanation",
]
META["headers"] = HEADERS
STATUSES = {
    "all": "All results",
    "matched": "Both sides found (same date)",
    "possible": "Possible match (different dates)",
    "unmatched": "Opposite report not found",
    "ambiguous": "Multiple possible pairings",
    "cannot_evaluate": "Committee not found in filer data",
}


def render_fields(form):
    f = form or {}
    def value(key, default=""):
        return html_escape(str(f.get(key, default)))
    options = "".join(
        f'<option value="{key}"{" selected" if f.get("match_status", "all") == key else ""}>{label}</option>'
        for key, label in STATUSES.items()
    )
    return f"""
    <div class="row" style="display:flex;gap:14px;flex-wrap:wrap;align-items:end;">
      <label>Committee ID (either side, optional)<br><input name="committee_id" inputmode="numeric" value="{value('committee_id')}"></label>
      <label>Start date<br><input type="date" name="start_date" required value="{value('start_date')}"></label>
      <label>End date<br><input type="date" name="end_date" required value="{value('end_date')}"></label>
      <label>Search within this many days<br><input type="number" name="date_tolerance" min="0" max="30" value="{value('date_tolerance', '7')}" style="width:100px;"></label>
      <label>Results<br><select name="match_status">{options}</select></label>
      <label>Maximum result rows<br><input type="number" name="max_rows" min="1" max="100000" value="{value('max_rows', '5000')}" style="width:110px;"></label>
    </div>
    <p class="hint">Cash Expenditure / Cash Contribution only, with explicit committee IDs.
    At least one report must fall within the inclusive date range; the opposite report may
    fall outside it within the chosen day window. Amounts must agree to the cent.
    Different dates are possible matches. Multiple candidates remain unresolved.</p>
    <p class="hint">Uses the current derived committee ledger. Missing IDs, undated or nonpositive
    amounts, and other transaction types are outside this check. Presence in filer data
    does not establish PAC type or registration on the transaction date.
    Not found means not found in the loaded data and search window, not a failure to file.
    The row limit applies after matching and status filtering; increase it or export with a larger limit for more results.</p>
    """


def _options(form):
    f = form or {}
    try:
        start = date.fromisoformat(f.get("start_date", ""))
        end = date.fromisoformat(f.get("end_date", ""))
    except (ValueError, TypeError):
        raise ValueError("Enter valid start and end dates.") from None
    if start > end:
        raise ValueError("Start date must be on or before end date.")
    try:
        tolerance = int(f.get("date_tolerance", "7"))
        limit = int(f.get("max_rows", "5000"))
    except (ValueError, TypeError):
        raise ValueError("Day window and maximum rows must be whole numbers.") from None
    if not 0 <= tolerance <= 30 or not 1 <= limit <= 100000:
        raise ValueError("Day window must be 0–30 and maximum rows must be 1–100000.")
    committee = str(f.get("committee_id", "") or "").strip()
    if committee and (not committee.isascii() or not committee.isdigit()):
        raise ValueError("Enter one numeric committee ID, or leave it blank for all committees.")
    status = f.get("match_status", "all")
    if status not in STATUSES:
        raise ValueError("Choose a valid result status.")
    return start, end, tolerance, limit, committee, status


def _load_reports(conn, start, end, tolerance, committee):
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")}
    if not {"committee_money_edges", "filers"} <= names:
        raise RuntimeError("Committee ledger or filer data is unavailable. Run scripts/build_investigation_data.py after building the transaction database.")
    # A candidate outside the requested dates can itself have a competing report
    # another window away. Load two windows so boundary matches are not falsely unique.
    lower = max(date.min.toordinal(), start.toordinal() - 2 * tolerance)
    upper = min(date.max.toordinal(), end.toordinal() + 2 * tolerance)
    params = [date.fromordinal(lower).isoformat(), date.fromordinal(upper).isoformat()]
    clause = ""
    if committee:
        clause = "AND (source_committee_id = ? OR target_committee_id = ?)"
        params.extend([committee, committee])
    return [dict(r) for r in conn.execute(f"""
        SELECT e.edge_id, e.transaction_id, e.transaction_date, e.amount, e.reporter_role,
            e.source_committee_id, e.target_committee_id,
            e.source_committee_name, e.target_committee_name,
            EXISTS(SELECT 1 FROM filers f WHERE f.filer_id = e.source_committee_id)
            AND EXISTS(SELECT 1 FROM filers f WHERE f.filer_id = e.target_committee_id)
            AS known_filers
        FROM committee_money_edges e
        WHERE transaction_date BETWEEN ? AND ?
          AND ((reporter_role = 'source' AND subtype = 'Cash Expenditure')
            OR (reporter_role = 'target' AND subtype = 'Cash Contribution'))
          {clause}
        ORDER BY transaction_date, edge_id
    """, params)]


def _reconcile(reports, start, end, tolerance):
    groups = defaultdict(list)
    for r in reports:
        r["day"] = date.fromisoformat(r["transaction_date"]).toordinal()
        r["cents"] = Decimal(str(r["amount"])).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        r["key"] = (r["source_committee_id"], r["target_committee_id"], r["cents"])
        groups[(*r["key"], r["reporter_role"])].append(r)
    # _load_reports already orders by date and edge_id, including within each group.
    days = {key: [r["day"] for r in group] for key, group in groups.items()}

    def candidates(r):
        role = "target" if r["reporter_role"] == "source" else "source"
        key = (*r["key"], role)
        dates = days.get(key, [])
        lo = bisect_left(dates, r["day"] - tolerance)
        hi = bisect_right(dates, r["day"] + tolerance)
        return groups.get(key, [])[lo:hi]

    seen = set()
    for r in reports:
        if not start.isoformat() <= r["transaction_date"] <= end.isoformat() or r["edge_id"] in seen:
            continue
        other = candidates(r)
        pair = None
        if not r["known_filers"]:
            status = "cannot_evaluate"
            explanation = "At least one committee ID is absent from the loaded filer data; Oregon committee coverage is unconfirmed."
        elif not other:
            status = "unmatched"
            missing = "contribution" if r["reporter_role"] == "source" else "expenditure"
            explanation = f"No corresponding cash {missing} found for these committee IDs and amount within {tolerance} days. Check coverage, IDs, amendments, dates, and amounts."
        elif len(other) != 1 or len(candidates(other[0])) != 1:
            status = "ambiguous"
            explanation = "Multiple pairings are possible on one or both sides. No report has been automatically assigned or reused."
        else:
            pair = other[0]
            seen.add(pair["edge_id"])
            status = "matched" if pair["day"] == r["day"] else "possible"
            explanation = "Unique reciprocal cash reports agree on committee IDs and amount. " + (
                "Transaction dates also agree." if status == "matched" else "Transaction dates differ; verify that these describe the same transfer."
            )
            if not start.isoformat() <= pair["transaction_date"] <= end.isoformat():
                explanation += " The counterpart is outside the selected date range."
        seen.add(r["edge_id"])
        source = r if r["reporter_role"] == "source" else pair
        target = r if r["reporter_role"] == "target" else pair
        def fields(report):
            if report is None:
                return ("", "", "")
            return report["transaction_id"], report["transaction_date"], f'{report["cents"]:.2f}'
        yield status, (
            STATUSES[status], r["source_committee_id"], r["source_committee_name"],
            r["target_committee_id"], r["target_committee_name"],
            *fields(source), *fields(target),
            abs(r["day"] - pair["day"]) if pair else "", len(other),
            ", ".join(x["transaction_id"] for x in other), explanation,
        )


def _iter_rows(form, preview_limit=None):
    start, end, tolerance, limit, committee, status = _options(form)
    conn = connect_ro()
    try:
        conn.row_factory = sqlite3.Row
        reports = _load_reports(conn, start, end, tolerance, committee)
    finally:
        conn.close()
    # Build the complete candidate set before limiting any matched results.
    remaining = min(limit, preview_limit) if preview_limit is not None else limit
    for result_status, row in _reconcile(reports, start, end, tolerance):
        if status == "all" or status == result_status:
            yield row
            remaining -= 1
            if not remaining:
                break


def _query(form):
    return list(_iter_rows(form))


def run(form):
    return HEADERS, _query(form)


def preview(form, limit):
    return HEADERS, list(_iter_rows(form, limit))


def export_rows(form):
    return _iter_rows(form)
