# queries/address_search.py
# Search transactions by parsed address components and normalized full address.


from typing import Iterable, List, Tuple

from cfor.common import connect_ro, html_escape, normalize_search_text
from cfor.queries._transaction_search import (
    ADDRESS_HEADERS,
    TRANSACTION_HEADERS,
    add_filer_date_amount_filters,
    like_predicate,
    transaction_rows,
)

US_STATES = ["","AL","AK","AZ","AR","CA","CO","CT","DE","DC","FL","GA","HI","ID","IL","IN","IA","KS","KY","LA","ME","MD","MA","MI","MN","MS","MO","MT","NE","NV","NH","NJ","NM","NY","NC","ND","OH","OK","OR","PA","RI","SC","SD","TN","TX","UT","VT","VA","WA","WV","WI","WY"]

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
    "key": "address_search",
    "name": "Address Search",
    "description": "Find transactions using house number, street name/type, city, state, ZIP, or normalized full address text.",
    "supports_record_scope": True,
}
HEADERS = TRANSACTION_HEADERS + ADDRESS_HEADERS
META["headers"] = HEADERS

STREET_TYPES = ["","ave","st","rd","dr","ln","blvd","ct","cir","pl","ter","way","loop","hwy","pkwy","trl","vw","sq","plz","aly","row"]
DIRECTIONS_SIMPLE = ["","N","S","E","W","NE","NW","SE","SW"]


def render_fields(form) -> str:
    f = form or {}
    full_address = html_escape(f.get("full_address", ""))
    house_number = html_escape(f.get("house_number", ""))
    street_name = html_escape(f.get("street_name", ""))
    city = html_escape(f.get("city", ""))
    zip5 = html_escape(f.get("zip5", ""))
    filer_ids = html_escape(f.get("filer_ids", ""))
    start_date = html_escape(f.get("start_date", ""))
    end_date = html_escape(f.get("end_date", ""))
    min_amount = html_escape(f.get("min_amount", ""))
    max_amount = html_escape(f.get("max_amount", ""))
    max_rows = html_escape(f.get("max_rows", "5000"))

    return f"""
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <label style="flex:1 1 360px;"><b>Full address contains</b><br>
        <input type="text" name="full_address" value="{full_address}" style="width:100%;" placeholder="Example: 123 first ave">
      </label>
      <label>House #<br><input type="text" name="house_number" value="{house_number}" style="width:90px;"></label>
      <label>Pre-dir<br><select name="predir" style="width:90px;">{_select_options(DIRECTIONS_SIMPLE, f.get("predir", ""))}</select></label>
      <label>Street name contains<br><input type="text" name="street_name" value="{street_name}" style="width:220px;"></label>
      <label>Street type<br><select name="street_type" style="width:110px;">{_select_options(STREET_TYPES, f.get("street_type", ""))}</select></label>
      <label>Post-dir<br><select name="postdir" style="width:90px;">{_select_options(DIRECTIONS_SIMPLE, f.get("postdir", ""))}</select></label>
    </div>

    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <label>City contains<br><input type="text" name="city" value="{city}" style="width:180px;"></label>
      <label>State<br><select name="state" style="min-width:120px;">{_select_options(US_STATES, (f.get("state") or "").upper())}</select></label>
      <label>ZIP5<br><input type="text" name="zip5" value="{zip5}" maxlength="5" style="width:90px;"></label>
      <label>Subtype<br><select name="subtype" style="min-width:240px;">{_select_options(SUBTYPES, f.get("subtype", ""))}</select></label>
      <label>Max rows<br><input type="number" name="max_rows" value="{max_rows}" min="1" max="1048000" style="width:110px;"></label>
    </div>

    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <div style="flex:1 1 260px;"><label for="filer_ids"><b>Filer ID(s)</b></label><br><textarea id="filer_ids" name="filer_ids" rows="2">{filer_ids}</textarea></div>
      <label>Start date<br><input type="date" name="start_date" value="{start_date}"></label>
      <label>End date<br><input type="date" name="end_date" value="{end_date}"></label>
      <label>Min amount<br><input type="number" step="0.01" name="min_amount" value="{min_amount}" style="width:130px;"></label>
      <label>Max amount<br><input type="number" step="0.01" name="max_amount" value="{max_amount}" style="width:130px;"></label>
    </div>
    """


def _build_where(form, *, indexed=False):
    f = form or {}
    clauses = []
    params: List = []

    full_address = normalize_search_text(f.get("full_address", ""))
    if full_address:
        clauses.append(like_predicate("address_full_norm", indexed))
        params.append(f"%{full_address}%")

    house_number = normalize_search_text(f.get("house_number", ""))
    if house_number:
        clauses.append("addr_house_number = ?")
        params.append(house_number)

    for form_key, col in [("predir","addr_predir"),("postdir","addr_postdir")]:
        val = (f.get(form_key) or "").strip().upper()
        if val:
            clauses.append(f"{col} = ?")
            params.append(val)

    street_name = normalize_search_text(f.get("street_name", ""))
    if street_name:
        clauses.append(like_predicate("addr_street_name", indexed))
        params.append(f"%{street_name}%")

    street_type = (f.get("street_type") or "").strip().lower()
    if street_type:
        clauses.append("addr_street_type = ?")
        params.append(street_type)

    add_filer_date_amount_filters(clauses, params, f)

    state = (f.get("state") or "").strip().upper()
    if state:
        clauses.append("state_norm = ?")
        params.append(state)

    city = normalize_search_text(f.get("city", ""))
    if city:
        clauses.append(like_predicate("city_norm", indexed))
        params.append(f"%{city}%")

    z = "".join(ch for ch in (f.get("zip5") or "") if ch.isdigit())[:5]
    if z:
        clauses.append("zip5 = ?")
        params.append(z)

    where_sql = "WHERE " + " AND ".join(clauses) if clauses else ""
    return where_sql, params


def _query(form, limit=None) -> List[Tuple]:
    return list(transaction_rows(connect_ro, form, _build_where, limit, address=True))


def run(form):
    return HEADERS, _query(form)


def preview(form, limit):
    return HEADERS, _query(form, limit)


def export_rows(form) -> Iterable[Tuple]:
    return transaction_rows(connect_ro, form, _build_where, address=True)
