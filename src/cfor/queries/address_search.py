# queries/address_search.py
# Search transactions by parsed address components and normalized full address.


from typing import Iterable, List, Tuple, Optional
from cfor.common import (
    connect_ro,
    html_escape,
    normalize_name,
    normalize_search_text,
    parse_id_list,
    transaction_source,
)

US_STATES = ["","AL","AK","AZ","AR","CA","CO","CT","DE","DC","FL","GA","HI","ID","IL","IN","IA","KS","KY","LA","ME","MD","MA","MI","MN","MS","MO","MT","NE","NV","NH","NJ","NM","NY","NC","ND","OH","OK","OR","PA","RI","SC","SD","TN","TX","UT","VT","VA","WA","WV","WI","WY"]

SUBTYPES = ["","Cash Contribution","Cash Expenditure","In-Kind Contribution","Personal Expenditure for Reimbursement","Miscellaneous Other Receipt","Miscellaneous Other Disbursement","Items Sold at Fair Market Value","Account Payable","Return or Refund of Contribution","Refunds and Rebates","Loan Received (Non-Exempt)","Loan Payment (Non-Exempt)","Cash Balance Adjustment"]

DIRECTIONS = [("", "(Any)"), ("money_in", "Money in / contributions / receipts"), ("money_out", "Money out / expenditures / disbursements"), ("adjustment", "Adjustments"), ("other", "Other")]

SEARCH_TYPES = [("contains","Contains"),("starts_with","Starts with"),("ends_with","Ends with"),("exact","Exact match")]

YESNO_ANY = [("", "(Any)"), ("1", "Yes"), ("0", "No")]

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
    for item in values:
        if isinstance(item, tuple):
            value, label = item
        else:
            value, label = item, item if item else "(Any)"
        sel = " selected" if str(value) == str(selected or "") else ""
        out.append(f'<option value="{html_escape(str(value))}"{sel}>{html_escape(str(label))}</option>')
    return "\n".join(out)

def _to_float(value):
    try:
        if value is None or str(value).strip() == "":
            return None
        return float(value)
    except Exception:
        return None

def _to_int(value, default=None):
    try:
        if value is None or str(value).strip() == "":
            return default
        return int(value)
    except Exception:
        return default

def _yn(value):
    if value in ("1", 1, True):
        return 1
    if value in ("0", 0, False):
        return 0
    return None

def _like_pattern(search_text, search_type):
    if search_type == "starts_with":
        return f"{search_text}%"
    if search_type == "ends_with":
        return f"%{search_text}"
    if search_type == "exact":
        return search_text
    return f"%{search_text}%"

def _search_predicate(column, search_type):
    return f"{column} = ?" if search_type == "exact" else f"{column} LIKE ?"

def _add_filer_date_amount_filters(clauses, params, f, alias=""):
    p = f"{alias}." if alias else ""

    filer_ids = parse_id_list(f.get("filer_ids", ""))
    if filer_ids:
        placeholders = ",".join("?" for _ in filer_ids)
        clauses.append(f"{p}FILER_ID IN ({placeholders})")
        params.extend(filer_ids)

    filer_name = normalize_search_text(f.get("filer_name", ""))
    if filer_name:
        clauses.append(f"{p}filer_norm LIKE ?")
        params.append(f"%{filer_name}%")

    start_date = (f.get("start_date") or "").strip()
    end_date = (f.get("end_date") or "").strip()
    if start_date:
        clauses.append(f"{p}tran_date_iso >= ?")
        params.append(start_date)
    if end_date:
        clauses.append(f"{p}tran_date_iso <= ?")
        params.append(end_date)

    subtype = (f.get("subtype") or "").strip()
    if subtype:
        clauses.append(f"{p}SUBTYPE = ?")
        params.append(subtype)

    direction = (f.get("direction") or "").strip()
    if direction:
        clauses.append(f"{p}transaction_direction = ?")
        params.append(direction)

    min_amount = _to_float(f.get("min_amount"))
    max_amount = _to_float(f.get("max_amount"))
    if min_amount is not None:
        clauses.append(f"{p}amount_num >= ?")
        params.append(min_amount)
    if max_amount is not None:
        clauses.append(f"{p}amount_num <= ?")
        params.append(max_amount)

    return clauses, params

TRANSACTION_HEADERS = [
    "tran_id","original_id","tran_status","tran_date_iso","filer_id","filer",
    "contributor_payee","book_type","subtype","amount","aggregate_amount",
    "transaction_direction","contributor_payee_committee_id","emp_name",
    "occupation","city","state","zip5","addr_line1","addr_line2",
    "purpose_codes","purpose_desc","filed_date_iso","source_line_number",
    "source_process_status","is_deleted","is_complete"
]

SQL_TRANSACTION_SELECT = """
SELECT
    TRAN_ID AS tran_id,
    ORIGINAL_ID AS original_id,
    TRAN_STATUS AS tran_status,
    tran_date_iso,
    FILER_ID AS filer_id,
    FILER AS filer,
    CONTRIBUTOR_PAYEE AS contributor_payee,
    BOOK_TYPE AS book_type,
    SUBTYPE AS subtype,
    amount_num AS amount,
    aggregate_amount_num AS aggregate_amount,
    transaction_direction,
    CONTRIBUTOR_PAYEE_COMMITTEE_ID AS contributor_payee_committee_id,
    EMP_NAME AS emp_name,
    OCCPTN_TXT AS occupation,
    CITY AS city,
    STATE AS state,
    zip5,
    ADDR_LINE1 AS addr_line1,
    ADDR_LINE2 AS addr_line2,
    PURPOSE_CODES AS purpose_codes,
    PURP_DESC AS purpose_desc,
    filed_date_iso,
    source_line_number,
    source_process_status,
    is_deleted,
    is_complete
FROM {transaction_source}
"""

def _format_transaction_rows(rows):
    formatted = []
    for r in rows:
        r = list(r)
        r[9] = fmt_money(r[9])
        r[10] = fmt_money(r[10])
        formatted.append(tuple(r))
    return formatted

META = {
    "key": "address_search",
    "name": "Address Search",
    "description": "Find transactions using house number, street name/type, city, state, ZIP, or normalized full address text.",
    "supports_record_scope": True,
}
HEADERS = TRANSACTION_HEADERS + ["addr_house_number","addr_predir","addr_street_name","addr_street_type","addr_postdir","addr_unit_type","addr_unit_number","addr_parse_confidence"]
META["headers"] = HEADERS

STREET_TYPES = ["","ave","st","rd","dr","ln","blvd","ct","cir","pl","ter","way","loop","hwy","pkwy","trl","vw","sq","plz","aly","row"]
DIRECTIONS_SIMPLE = ["","N","S","E","W","NE","NW","SE","SW"]

SQL_SELECT = """
SELECT
    TRAN_ID AS tran_id, ORIGINAL_ID AS original_id, TRAN_STATUS AS tran_status,
    tran_date_iso, FILER_ID AS filer_id, FILER AS filer,
    CONTRIBUTOR_PAYEE AS contributor_payee, BOOK_TYPE AS book_type, SUBTYPE AS subtype,
    amount_num AS amount, aggregate_amount_num AS aggregate_amount, transaction_direction,
    CONTRIBUTOR_PAYEE_COMMITTEE_ID AS contributor_payee_committee_id, EMP_NAME AS emp_name,
    OCCPTN_TXT AS occupation, CITY AS city, STATE AS state, zip5,
    ADDR_LINE1 AS addr_line1, ADDR_LINE2 AS addr_line2, PURPOSE_CODES AS purpose_codes,
    PURP_DESC AS purpose_desc, filed_date_iso, source_line_number,
    source_process_status, is_deleted, is_complete,
    addr_house_number, addr_predir, addr_street_name, addr_street_type,
    addr_postdir, addr_unit_type, addr_unit_number, addr_parse_confidence
FROM {transaction_source}
"""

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
      <div style="flex:1 1 260px;"><label><b>Filer ID(s)</b></label><br><textarea name="filer_ids" rows="2">{filer_ids}</textarea></div>
      <label>Start date<br><input type="date" name="start_date" value="{start_date}"></label>
      <label>End date<br><input type="date" name="end_date" value="{end_date}"></label>
      <label>Min amount<br><input type="number" step="0.01" name="min_amount" value="{min_amount}" style="width:130px;"></label>
      <label>Max amount<br><input type="number" step="0.01" name="max_amount" value="{max_amount}" style="width:130px;"></label>
    </div>
    """

def _query(form) -> List[Tuple]:
    f = form or {}
    clauses = []
    params: List = []

    full_address = normalize_search_text(f.get("full_address", ""))
    if full_address:
        clauses.append("address_full_norm LIKE ?")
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
        clauses.append("addr_street_name LIKE ?")
        params.append(f"%{street_name}%")

    street_type = (f.get("street_type") or "").strip().lower()
    if street_type:
        clauses.append("addr_street_type = ?")
        params.append(street_type)

    _add_filer_date_amount_filters(clauses, params, f)

    state = (f.get("state") or "").strip().upper()
    if state:
        clauses.append("state_norm = ?")
        params.append(state)

    city = normalize_search_text(f.get("city", ""))
    if city:
        clauses.append("city_norm LIKE ?")
        params.append(f"%{city}%")

    z = "".join(ch for ch in (f.get("zip5") or "") if ch.isdigit())[:5]
    if z:
        clauses.append("zip5 = ?")
        params.append(z)

    where_sql = "WHERE " + " AND ".join(clauses) if clauses else ""
    max_rows = max(1, min(_to_int(f.get("max_rows"), 5000) or 5000, 1048000))
    sql = (
        SQL_SELECT.format(transaction_source=transaction_source(f))
        + "\n"
        + where_sql
        + "\nORDER BY tran_date_iso DESC, amount_num DESC, TRAN_ID DESC\nLIMIT ?"
    )
    params.append(max_rows)

    conn = connect_ro()
    rows = conn.execute(sql, params).fetchall()

    formatted = []
    for r in rows:
        r = list(r)
        r[9] = fmt_money(r[9])
        r[10] = fmt_money(r[10])
        formatted.append(tuple(r))
    return formatted

def run(form):
    return HEADERS, _query(form)

def export_rows(form) -> Iterable[Tuple]:
    return _query(form)
