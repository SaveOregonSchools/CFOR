"""Conservative, symmetric reconciliation of committee cash reports."""

from __future__ import annotations

from contextlib import closing
from datetime import date
from heapq import nsmallest

from cfor.cash_ledger import groups
from cfor.common import connect_ro, html_escape


META = {
    "key": "committee_reconciliation",
    "name": "Committee Transaction Reconciliation",
    "description": "Compare committee cash expenditures with recipient contributions, including split payments, combined receipts and competing reports.",
}
HEADERS = [
    "match_status", "sender_id", "sender", "recipient_id", "recipient",
    "expenditure_transaction_id", "expenditure_date", "expenditure_amount",
    "contribution_transaction_id", "contribution_date", "contribution_amount",
    "date_difference_days", "candidate_count", "candidate_transaction_ids", "explanation",
    "expenditure_parts", "contribution_parts",
]
META["headers"] = HEADERS
STATUSES = {
    "all": "All results",
    "matched": "Both sides found (same date)",
    "possible": "Possible match (different dates)",
    "combined": "Possible combined report (two to one)",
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
    A unique pair takes priority. Two reports may explain one payment on the other side.
    Combined totals and differing dates need review. Competing candidates remain unresolved.</p>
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


def _format(group, start, end, tolerance):
    reports = group.reports
    status = group.status
    source = [r for r in reports if r.sender]
    target = [r for r in reports if not r.sender]
    record = reports[0].values
    if status == "cannot_evaluate":
        explanation = "At least one committee ID is absent from the loaded filer data."
    elif status == "unmatched":
        explanation = (
            f"No matching opposite cash report or two-part combination within {tolerance} days. "
            "Check coverage, identifiers, dates and amendments."
        )
    elif status == "ambiguous":
        explanation = (
            "Several assignments are possible or another report has a competing claim. "
            "Candidate IDs are examples. No assignment made."
        )
    elif status == "combined":
        explanation = (
            "Two expenditures equal one receipt." if len(source) == 2
            else "Two receipts equal one expenditure."
        ) + " Side amounts are totals. Verify the original reports and payment references before grouping."
    elif status == "matched":
        explanation = "Unique reciprocal reports agree on committee IDs, cash amount and date."
    else:
        explanation = "Unique reciprocal reports agree on committee IDs and amount. Verify the date difference."
    if any(not start <= r.day <= end for r in reports):
        explanation += " A counterpart is outside the selected date range."

    def money(cents):
        return f"{cents // 100}.{cents % 100:02d}"

    def fields(side):
        if not side:
            return "", "", ""
        return (", ".join(r.tid for r in side), ", ".join(r.iso for r in side),
                money(sum(r.cents for r in side)))

    def parts(side):
        return ", ".join(money(r.cents) for r in side) if len(side) > 1 else ""

    candidates = group.alternatives or tuple(r.tid for r in reports[1:])
    return (
        STATUSES[status], record[6], record[8], record[7], record[9],
        *fields(source), *fields(target),
        reports[-1].day - reports[0].day if len(reports) > 1 else "",
        len(candidates), ", ".join(candidates), explanation, parts(source), parts(target),
    )


def _iter_rows(form, preview_limit=None):
    start, end, tolerance, limit, committee, status = _options(form)
    lo, hi = start.toordinal(), end.toordinal()
    if preview_limit is not None:
        limit = min(limit, preview_limit)

    def eligible(conn):
        for group in groups(conn, tolerance, start=start, end=end, committee=committee):
            if status != "all" and status != group.status:
                continue
            for r in group.reports:
                if lo <= r.day <= hi:
                    yield (r.day, r.edge), group
                    break

    # Retain only the requested chronological prefix after evaluating rivals.
    with closing(connect_ro()) as conn:
        selected = nsmallest(limit, eligible(conn), key=lambda item: item[0])
    for _, group in selected:
        yield _format(group, lo, hi, tolerance)


def _query(form):
    return list(_iter_rows(form))


def run(form):
    return HEADERS, _query(form)


def preview(form, limit):
    return HEADERS, list(_iter_rows(form, limit))


def export_rows(form):
    return _iter_rows(form)
