# queries/transactions_search.py
# General transaction search for the Oregon Campaign Finance database.

from typing import Iterable, List, Tuple, Optional

from cfor.common import connect_ro, html_escape, normalize_search_text
from cfor.queries._transaction_search import (
    TRANSACTION_HEADERS,
    add_contributor_filter,
    add_filer_date_amount_filters,
    like_predicate,
    transaction_rows,
)


META = {
    "key": "transactions_search",
    "name": "Transaction Search",
    "description": "Search by filer, contributor or payee. Narrow the results by date, amount, location, employer, occupation or transaction type.",
    "supports_record_scope": True,
}

HEADERS = TRANSACTION_HEADERS
META["headers"] = HEADERS

US_STATES = [
    "", "AL","AK","AZ","AR","CA","CO","CT","DE","DC","FL","GA","HI","ID","IL","IN","IA",
    "KS","KY","LA","ME","MD","MA","MI","MN","MS","MO","MT","NE","NV","NH","NJ","NM","NY",
    "NC","ND","OH","OK","OR","PA","RI","SC","SD","TN","TX","UT","VT","VA","WA","WV","WI","WY"
]

SUBTYPES = [
    "",
    "Cash Contribution",
    "Cash Expenditure",
    "In-Kind Contribution",
    "Personal Expenditure for Reimbursement",
    "Miscellaneous Other Receipt",
    "Miscellaneous Other Disbursement",
    "Items Sold at Fair Market Value",
    "Account Payable",
    "Return or Refund of Contribution",
    "Refunds and Rebates",
    "Loan Received (Non-Exempt)",
    "Loan Payment (Non-Exempt)",
    "Cash Balance Adjustment",
]

DIRECTIONS = [
    ("", "(Any)"),
    ("money_in", "Money in / contributions / receipts"),
    ("money_out", "Money out / expenditures / disbursements"),
    ("adjustment", "Adjustments"),
    ("other", "Other"),
]

YESNO_ANY = [
    ("", "(Any)"),
    ("1", "Yes"),
    ("0", "No"),
]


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


def render_fields(form) -> str:
    f = form or {}

    filer_ids = html_escape(f.get("filer_ids", ""))
    filer_name = html_escape(f.get("filer_name", ""))
    contributor = html_escape(f.get("contributor_payee", ""))
    employer = html_escape(f.get("employer", ""))
    occupation = html_escape(f.get("occupation", ""))
    city = html_escape(f.get("city", ""))
    zip5 = html_escape(f.get("zip5", ""))
    house_number = html_escape(f.get("house_number", ""))
    street_name = html_escape(f.get("street_name", ""))
    purpose = html_escape(f.get("purpose", ""))
    min_amount = html_escape(f.get("min_amount", ""))
    max_amount = html_escape(f.get("max_amount", ""))
    start_date = html_escape(f.get("start_date", ""))
    end_date = html_escape(f.get("end_date", ""))
    max_rows = html_escape(f.get("max_rows", "5000"))

    subtype_opts = _select_options(SUBTYPES, f.get("subtype", ""))
    state_opts = _select_options(US_STATES, (f.get("state") or "").upper())
    direction_opts = _select_options(DIRECTIONS, f.get("direction", ""))
    out_state_opts = _select_options(YESNO_ANY, f.get("out_of_state", ""))
    committee_opts = _select_options(YESNO_ANY, f.get("committee_transaction", ""))
    misc_opts = _select_options(YESNO_ANY, f.get("misc_transaction", ""))
    changed_opts = _select_options(YESNO_ANY, f.get("changed_transactions", ""))

    return f"""
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <div style="flex:1 1 320px;">
        <label for="filer_ids"><b>Filer ID(s)</b></label><br>
        <textarea id="filer_ids" name="filer_ids" rows="3" placeholder="20410, 19763, 19050">{filer_ids}</textarea>
        <div class="hint">Separate IDs with spaces, commas, semicolons or new lines.</div>
      </div>

      <div style="flex:1 1 320px;">
        <label for="filer_name"><b>Filer name contains</b></label><br>
        <input type="text" id="filer_name" name="filer_name" value="{filer_name}" style="width:100%;">
        <div class="hint">Capitalization and most punctuation are ignored.</div>
      </div>

      <div style="flex:1 1 320px;">
        <label for="contributor_payee"><b>Contributor / Payee contains</b></label><br>
        <input type="text" id="contributor_payee" name="contributor_payee" value="{contributor}" style="width:100%;">
        <div class="hint">Enter all or part of a person or organization name.</div>
      </div>
    </div>

    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <label>Start date<br>
        <input type="date" name="start_date" value="{start_date}">
      </label>
      <label>End date<br>
        <input type="date" name="end_date" value="{end_date}">
      </label>
      <label>Subtype<br>
        <select name="subtype" style="min-width:240px;">{subtype_opts}</select>
      </label>
      <label>Direction<br>
        <select name="direction" style="min-width:240px;">{direction_opts}</select>
      </label>
      <label>Min amount<br>
        <input type="number" step="0.01" name="min_amount" value="{min_amount}" style="width:130px;">
      </label>
      <label>Max amount<br>
        <input type="number" step="0.01" name="max_amount" value="{max_amount}" style="width:130px;">
      </label>
    </div>

    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <label>Contributor/payee state<br>
        <select name="state" style="min-width:120px;">{state_opts}</select>
      </label>
      <label>Out of state?<br>
        <select name="out_of_state" style="min-width:120px;">{out_state_opts}</select>
      </label>
      <label>City contains<br>
        <input type="text" name="city" value="{city}" style="width:180px;">
      </label>
      <label>ZIP5<br>
        <input type="text" name="zip5" value="{zip5}" maxlength="5" style="width:90px;">
      </label>
      <label>Committee transaction?<br>
        <select name="committee_transaction" style="min-width:120px;">{committee_opts}</select>
      </label>
      <label>Misc transaction?<br>
        <select name="misc_transaction" style="min-width:120px;">{misc_opts}</select>
      </label>
      <label>Changed/replaced transaction?<br>
        <select name="changed_transactions" style="min-width:170px;">{changed_opts}</select>
      </label>
    </div>

    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <label>Employer contains<br>
        <input type="text" name="employer" value="{employer}" style="width:240px;">
      </label>
      <label>Occupation contains<br>
        <input type="text" name="occupation" value="{occupation}" style="width:240px;">
      </label>
      <label>House #<br>
        <input type="text" name="house_number" value="{house_number}" style="width:90px;">
      </label>
      <label>Street name contains<br>
        <input type="text" name="street_name" value="{street_name}" style="width:220px;">
      </label>
      <label>Purpose contains<br>
        <input type="text" name="purpose" value="{purpose}" style="width:240px;">
      </label>
      <label>Max rows<br>
        <input type="number" name="max_rows" value="{max_rows}" min="1" max="1048000" style="width:110px;">
      </label>
    </div>
    """


def _yn(value) -> Optional[int]:
    if value in ("1", 1, True):
        return 1
    if value in ("0", 0, False):
        return 0
    return None


def _build_where(form, *, indexed=False):
    f = form or {}
    clauses = []
    params: List = []

    add_filer_date_amount_filters(clauses, params, f)
    add_contributor_filter(clauses, params, f, indexed)

    state = (f.get("state") or "").strip().upper()
    if state:
        clauses.append("state_norm = ?")
        params.append(state)

    out_of_state = _yn(f.get("out_of_state"))
    if out_of_state is not None:
        clauses.append("is_out_of_state = ?")
        params.append(out_of_state)

    committee_transaction = _yn(f.get("committee_transaction"))
    if committee_transaction is not None:
        clauses.append("is_committee_transaction = ?")
        params.append(committee_transaction)

    misc_transaction = _yn(f.get("misc_transaction"))
    if misc_transaction is not None:
        clauses.append("is_misc_transaction = ?")
        params.append(misc_transaction)

    changed_transactions = _yn(f.get("changed_transactions"))
    if changed_transactions is not None:
        # Each scoped row is already one member of its full-history chain.
        # Probe for a second indexed match instead of grouping the entire table.
        # As with IN (GROUP BY ORIGINAL_ID), a NULL ID never passes either filter.
        exists = "EXISTS" if changed_transactions else "NOT EXISTS"
        clauses.append(f"""
            ORIGINAL_ID IS NOT NULL AND {exists} (
                SELECT 1 FROM transactions_all AS history
                WHERE history.ORIGINAL_ID = transactions.ORIGINAL_ID
                LIMIT 1 OFFSET 1
            )
        """)

    city = normalize_search_text(f.get("city", ""))
    if city:
        clauses.append(like_predicate("city_norm", indexed))
        params.append(f"%{city}%")

    z = "".join(ch for ch in (f.get("zip5") or "") if ch.isdigit())[:5]
    if z:
        clauses.append("zip5 = ?")
        params.append(z)

    employer = normalize_search_text(f.get("employer", ""))
    if employer:
        clauses.append(like_predicate("emp_name_norm", indexed))
        params.append(f"%{employer}%")

    occupation = normalize_search_text(f.get("occupation", ""))
    if occupation:
        clauses.append(like_predicate("occupation_norm", indexed))
        params.append(f"%{occupation}%")

    house_number = normalize_search_text(f.get("house_number", ""))
    if house_number:
        clauses.append("addr_house_number = ?")
        params.append(house_number)

    street_name = normalize_search_text(f.get("street_name", ""))
    if street_name:
        clauses.append(like_predicate("addr_street_name", indexed))
        params.append(f"%{street_name}%")

    purpose = normalize_search_text(f.get("purpose", ""))
    if purpose:
        clauses.append("(purpose_desc_norm LIKE ? OR EXISTS (SELECT 1 FROM purpose_codes pc WHERE pc.tran_id = transactions.TRAN_ID AND pc.purpose_code_norm LIKE ?))")
        params.extend([f"%{purpose}%", f"%{purpose}%"])

    where_sql = "WHERE " + " AND ".join(clauses) if clauses else ""
    return where_sql, params


def _query(form, limit=None) -> List[Tuple]:
    return list(transaction_rows(connect_ro, form, _build_where, limit))


def run(form):
    return HEADERS, _query(form)


def preview(form, limit):
    return HEADERS, _query(form, limit)


def export_rows(form) -> Iterable[Tuple]:
    return transaction_rows(connect_ro, form, _build_where)
