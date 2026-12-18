# queries/committee_transfers.py
# Focused search for committee-related transactions.


from typing import Iterable, List, Tuple

from cfor.common import connect_ro, html_escape, parse_id_list
from cfor.queries._transaction_search import (
    TRANSACTION_HEADERS,
    add_contributor_filter,
    add_filer_date_amount_filters,
    transaction_rows,
)

SUBTYPES = ["","Cash Contribution","Cash Expenditure","In-Kind Contribution","Personal Expenditure for Reimbursement","Miscellaneous Other Receipt","Miscellaneous Other Disbursement","Items Sold at Fair Market Value","Account Payable","Return or Refund of Contribution","Refunds and Rebates","Loan Received (Non-Exempt)","Loan Payment (Non-Exempt)","Cash Balance Adjustment"]

DIRECTIONS = [("", "(Any)"), ("money_in", "Money in / contributions / receipts"), ("money_out", "Money out / expenditures / disbursements"), ("adjustment", "Adjustments"), ("other", "Other")]


def _select_options(values, selected):
    out = []
    for item in values:
        if isinstance(item, tuple):
            value, label = item
        else:
            value, label = item, item if item else "(Any)"
        sel = " selected" if str(value) == str(selected or "") else ""
        out.append(f'<option value="{html_escape(str(value))}"{sel}>{html_escape(str(label))}</option>')
    return "\n".join(out)


META = {
    "key": "committee_transfers",
    "name": "Committee Transactions / Transfers",
    "description": "Find transactions involving another committee, based on CONTRIBUTOR_PAYEE_COMMITTEE_ID or committee-style BOOK_TYPE values.",
    "supports_record_scope": True,
}
HEADERS = TRANSACTION_HEADERS
META["headers"] = HEADERS


def render_fields(form) -> str:
    f = form or {}
    filer_ids = html_escape(f.get("filer_ids", ""))
    other_committee_ids = html_escape(f.get("other_committee_ids", ""))
    contributor = html_escape(f.get("contributor_payee", ""))
    start_date = html_escape(f.get("start_date", ""))
    end_date = html_escape(f.get("end_date", ""))
    min_amount = html_escape(f.get("min_amount", ""))
    max_amount = html_escape(f.get("max_amount", ""))
    max_rows = html_escape(f.get("max_rows", "5000"))

    return f"""
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <div style="flex:1 1 260px;"><label for="filer_ids"><b>Filer ID(s)</b></label><br><textarea id="filer_ids" name="filer_ids" rows="2">{filer_ids}</textarea></div>
      <div style="flex:1 1 260px;"><label for="other_committee_ids"><b>Contributor/Payee Committee ID(s)</b></label><br><textarea id="other_committee_ids" name="other_committee_ids" rows="2">{other_committee_ids}</textarea></div>
      <label style="flex:1 1 280px;">Contributor/payee contains<br><input type="text" name="contributor_payee" value="{contributor}" style="width:100%;"></label>
      <label>Direction<br><select name="direction" style="min-width:240px;">{_select_options(DIRECTIONS, f.get("direction", ""))}</select></label>
    </div>

    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <label>Start date<br><input type="date" name="start_date" value="{start_date}"></label>
      <label>End date<br><input type="date" name="end_date" value="{end_date}"></label>
      <label>Subtype<br><select name="subtype" style="min-width:240px;">{_select_options(SUBTYPES, f.get("subtype", ""))}</select></label>
      <label>Min amount<br><input type="number" step="0.01" name="min_amount" value="{min_amount}" style="width:130px;"></label>
      <label>Max amount<br><input type="number" step="0.01" name="max_amount" value="{max_amount}" style="width:130px;"></label>
      <label>Max rows<br><input type="number" name="max_rows" value="{max_rows}" min="1" max="1048000" style="width:110px;"></label>
    </div>
    """


def _build_where(form, *, indexed=False):
    f = form or {}
    clauses = ["is_committee_transaction = 1"]
    params: List = []

    other_ids = parse_id_list(f.get("other_committee_ids", ""))
    if other_ids:
        placeholders = ",".join("?" for _ in other_ids)
        clauses.append(f"CONTRIBUTOR_PAYEE_COMMITTEE_ID IN ({placeholders})")
        params.extend(other_ids)

    add_contributor_filter(clauses, params, f, indexed)
    add_filer_date_amount_filters(clauses, params, f)

    where_sql = "WHERE " + " AND ".join(clauses)
    return where_sql, params


def _query(form, limit=None) -> List[Tuple]:
    return list(transaction_rows(connect_ro, form, _build_where, limit))


def run(form):
    return HEADERS, _query(form)


def preview(form, limit):
    return HEADERS, _query(form, limit)


def export_rows(form) -> Iterable[Tuple]:
    return transaction_rows(connect_ro, form, _build_where)
