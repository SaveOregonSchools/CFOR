# queries/entity_summary.py
# Summarizes contributor/payee entities from the entities helper table.


from typing import Iterable, List, Tuple, Optional
from cfor.common import connect_ro, normalize_search_text, normalize_name, parse_id_list, html_escape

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
    "purpose_codes","purpose_desc","filed_date_iso","source_line_number"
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
    source_line_number
FROM transactions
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
    "key": "entity_summary",
    "name": "Entity Summary",
    "description": "Group contributor/payee records by normalized name and address details to find repeat entities and address clusters.",
}
HEADERS = [
    "entity_name_norm","contributor_payee","book_type","transaction_count",
    "first_tran_date","last_tran_date","total_amount","emp_name","occupation",
    "city_norm","state_norm","zip5","address_full_norm","addr_house_number",
    "addr_street_name","addr_street_type"
]
META["headers"] = HEADERS

def render_fields(form) -> str:
    f = form or {}
    entity = html_escape(f.get("entity", ""))
    employer = html_escape(f.get("employer", ""))
    occupation = html_escape(f.get("occupation", ""))
    city = html_escape(f.get("city", ""))
    zip5 = html_escape(f.get("zip5", ""))
    house_number = html_escape(f.get("house_number", ""))
    street_name = html_escape(f.get("street_name", ""))
    min_count = html_escape(f.get("min_count", ""))
    min_total = html_escape(f.get("min_total", ""))
    max_rows = html_escape(f.get("max_rows", "5000"))

    return f"""
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <label style="flex:1 1 320px;"><b>Entity/contributor/payee contains</b><br><input type="text" name="entity" value="{entity}" style="width:100%;"></label>
      <label>Book type<br><input type="text" name="book_type" value="{html_escape(f.get("book_type", ""))}" style="width:200px;" placeholder="Individual, Business Entity..."></label>
      <label>Min transaction count<br><input type="number" name="min_count" value="{min_count}" style="width:150px;"></label>
      <label>Min total amount<br><input type="number" step="0.01" name="min_total" value="{min_total}" style="width:150px;"></label>
      <label>Max rows<br><input type="number" name="max_rows" value="{max_rows}" min="1" max="100000" style="width:110px;"></label>
    </div>

    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <label>Employer contains<br><input type="text" name="employer" value="{employer}" style="width:220px;"></label>
      <label>Occupation contains<br><input type="text" name="occupation" value="{occupation}" style="width:220px;"></label>
      <label>City contains<br><input type="text" name="city" value="{city}" style="width:180px;"></label>
      <label>State<br><select name="state" style="min-width:120px;">{_select_options(US_STATES, (f.get("state") or "").upper())}</select></label>
      <label>ZIP5<br><input type="text" name="zip5" value="{zip5}" maxlength="5" style="width:90px;"></label>
      <label>House #<br><input type="text" name="house_number" value="{house_number}" style="width:90px;"></label>
      <label>Street name contains<br><input type="text" name="street_name" value="{street_name}" style="width:220px;"></label>
    </div>
    """

def _query(form) -> List[Tuple]:
    f = form or {}
    clauses = []
    params: List = []

    entity_raw = f.get("entity", "")
    entity_text = normalize_search_text(entity_raw)
    entity_name = normalize_name(entity_raw)
    if entity_text:
        clauses.append("(entity_text_norm LIKE ? OR entity_name_norm LIKE ?)")
        params.extend([f"%{entity_text}%", f"%{entity_name or entity_text}%"])

    book_type = normalize_search_text(f.get("book_type", ""))
    if book_type:
        clauses.append("LOWER(book_type) LIKE ?")
        params.append(f"%{book_type}%")

    employer = normalize_search_text(f.get("employer", ""))
    if employer:
        clauses.append("emp_name_norm LIKE ?")
        params.append(f"%{employer}%")

    occupation = normalize_search_text(f.get("occupation", ""))
    if occupation:
        clauses.append("occupation_norm LIKE ?")
        params.append(f"%{occupation}%")

    city = normalize_search_text(f.get("city", ""))
    if city:
        clauses.append("city_norm LIKE ?")
        params.append(f"%{city}%")

    state = (f.get("state") or "").strip().upper()
    if state:
        clauses.append("state_norm = ?")
        params.append(state)

    z = "".join(ch for ch in (f.get("zip5") or "") if ch.isdigit())[:5]
    if z:
        clauses.append("zip5 = ?")
        params.append(z)

    house_number = normalize_search_text(f.get("house_number", ""))
    if house_number:
        clauses.append("addr_house_number = ?")
        params.append(house_number)

    street_name = normalize_search_text(f.get("street_name", ""))
    if street_name:
        clauses.append("addr_street_name LIKE ?")
        params.append(f"%{street_name}%")

    min_count = _to_int(f.get("min_count"))
    if min_count is not None:
        clauses.append("transaction_count >= ?")
        params.append(min_count)

    min_total = _to_float(f.get("min_total"))
    if min_total is not None:
        clauses.append("total_amount >= ?")
        params.append(min_total)

    max_rows = max(1, min(_to_int(f.get("max_rows"), 5000) or 5000, 100000))
    where_sql = "WHERE " + " AND ".join(clauses) if clauses else ""

    sql = f"""
    SELECT
        entity_name_norm, contributor_payee, book_type, transaction_count,
        first_tran_date, last_tran_date, ROUND(total_amount, 2) AS total_amount,
        emp_name, occupation, city_norm, state_norm, zip5, address_full_norm,
        addr_house_number, addr_street_name, addr_street_type
    FROM entities
    {where_sql}
    ORDER BY total_amount DESC, transaction_count DESC, contributor_payee
    LIMIT ?
    """
    params.append(max_rows)

    conn = connect_ro()
    rows = conn.execute(sql, params).fetchall()

    formatted = []
    for r in rows:
        r = list(r)
        r[3] = fmt_int(r[3])
        r[6] = fmt_money(r[6])
        formatted.append(tuple(r))
    return formatted

def run(form):
    return HEADERS, _query(form)

def export_rows(form) -> Iterable[Tuple]:
    return _query(form)
