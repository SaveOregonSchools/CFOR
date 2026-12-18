# queries/amended_transaction_chains.py
# Shows original and amended/replacement transaction chains.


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
    "key": "amended_transaction_chains",
    "name": "Changed / Amended Transaction Chains",
    "description": "Find transactions where more than one row shares the same ORIGINAL_ID, returning the full chain together.",
    "supports_record_scope": True,
    "default_record_scope": "all",
    "record_scope_hint": "Full source history is the default here so every version in each changed chain is visible.",
}
HEADERS = ["chain_row_count"] + TRANSACTION_HEADERS
META["headers"] = HEADERS

SQL_SELECT = """
WITH chains AS (
    SELECT ORIGINAL_ID, COUNT(*) AS chain_row_count
    FROM transactions_all
    GROUP BY ORIGINAL_ID
    HAVING COUNT(*) > 1
)
SELECT
    chains.chain_row_count,
    t.TRAN_ID AS tran_id,
    t.ORIGINAL_ID AS original_id,
    t.TRAN_STATUS AS tran_status,
    t.tran_date_iso,
    t.FILER_ID AS filer_id,
    t.FILER AS filer,
    t.CONTRIBUTOR_PAYEE AS contributor_payee,
    t.BOOK_TYPE AS book_type,
    t.SUBTYPE AS subtype,
    t.amount_num AS amount,
    t.aggregate_amount_num AS aggregate_amount,
    t.transaction_direction,
    t.CONTRIBUTOR_PAYEE_COMMITTEE_ID AS contributor_payee_committee_id,
    t.EMP_NAME AS emp_name,
    t.OCCPTN_TXT AS occupation,
    t.CITY AS city,
    t.STATE AS state,
    t.zip5,
    t.ADDR_LINE1 AS addr_line1,
    t.ADDR_LINE2 AS addr_line2,
    t.PURPOSE_CODES AS purpose_codes,
    t.PURP_DESC AS purpose_desc,
    t.filed_date_iso,
    t.source_line_number,
    t.source_process_status,
    t.is_deleted,
    t.is_complete
FROM {transaction_source} t
JOIN chains ON chains.ORIGINAL_ID = t.ORIGINAL_ID
"""

def render_fields(form) -> str:
    f = form or {}
    original_ids = html_escape(f.get("original_ids", ""))
    filer_ids = html_escape(f.get("filer_ids", ""))
    contributor = html_escape(f.get("contributor_payee", ""))
    start_date = html_escape(f.get("start_date", ""))
    end_date = html_escape(f.get("end_date", ""))
    max_rows = html_escape(f.get("max_rows", "5000"))

    return f"""
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <div style="flex:1 1 260px;"><label><b>Original ID(s)</b></label><br><textarea name="original_ids" rows="2" placeholder="Optional">{original_ids}</textarea></div>
      <div style="flex:1 1 260px;"><label><b>Filer ID(s)</b></label><br><textarea name="filer_ids" rows="2" placeholder="20410, 19763, 19050">{filer_ids}</textarea></div>
      <label style="flex:1 1 260px;">Contributor/payee contains<br><input type="text" name="contributor_payee" value="{contributor}" style="width:100%;"></label>
      <label>Max rows<br><input type="number" name="max_rows" value="{max_rows}" min="1" max="1048000" style="width:110px;"></label>
    </div>

    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <label>Start date<br><input type="date" name="start_date" value="{start_date}"></label>
      <label>End date<br><input type="date" name="end_date" value="{end_date}"></label>
      <label>Subtype<br><select name="subtype" style="min-width:240px;">{_select_options(SUBTYPES, f.get("subtype", ""))}</select></label>
    </div>
    """

def _query(form) -> List[Tuple]:
    f = form or {}
    clauses = []
    params: List = []

    original_ids = parse_id_list(f.get("original_ids", ""))
    if original_ids:
        placeholders = ",".join("?" for _ in original_ids)
        clauses.append(f"t.ORIGINAL_ID IN ({placeholders})")
        params.extend(original_ids)

    filer_ids = parse_id_list(f.get("filer_ids", ""))
    if filer_ids:
        placeholders = ",".join("?" for _ in filer_ids)
        clauses.append(f"t.FILER_ID IN ({placeholders})")
        params.extend(filer_ids)

    contributor_raw = f.get("contributor_payee", "")
    contributor_name = normalize_name(contributor_raw)
    contributor_text = normalize_search_text(contributor_raw)
    if contributor_text:
        clauses.append("(t.contributor_payee_norm LIKE ? OR t.contributor_payee_name_norm LIKE ?)")
        params.extend([f"%{contributor_text}%", f"%{contributor_name or contributor_text}%"])

    start_date = (f.get("start_date") or "").strip()
    end_date = (f.get("end_date") or "").strip()
    if start_date:
        clauses.append("t.tran_date_iso >= ?")
        params.append(start_date)
    if end_date:
        clauses.append("t.tran_date_iso <= ?")
        params.append(end_date)

    subtype = (f.get("subtype") or "").strip()
    if subtype:
        clauses.append("t.SUBTYPE = ?")
        params.append(subtype)

    where_sql = "WHERE " + " AND ".join(clauses) if clauses else ""
    max_rows = max(1, min(_to_int(f.get("max_rows"), 5000) or 5000, 1048000))
    sql = (
        SQL_SELECT.format(transaction_source=transaction_source(f, default="all"))
        + "\n"
        + where_sql
        + "\nORDER BY t.ORIGINAL_ID, t.TRAN_ID\nLIMIT ?"
    )
    params.append(max_rows)

    conn = connect_ro()
    rows = conn.execute(sql, params).fetchall()

    formatted = []
    for r in rows:
        r = list(r)
        r[0] = fmt_int(r[0])
        r[10] = fmt_money(r[10])
        r[11] = fmt_money(r[11])
        formatted.append(tuple(r))
    return formatted

def run(form):
    return HEADERS, _query(form)

def export_rows(form) -> Iterable[Tuple]:
    return _query(form)
