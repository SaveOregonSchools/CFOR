# queries/transactions_search.py
# General transaction search for the Oregon Campaign Finance database.

from typing import Iterable, List, Tuple, Optional
from cfor.common import (
    connect_ro,
    html_escape,
    normalize_name,
    normalize_search_text,
    parse_id_list,
    transaction_source,
)

META = {
    "key": "transactions_search",
    "name": "Transaction Search",
    "description": (
        "Search Oregon campaign finance transactions by filer ID, filer name, contributor/payee, "
        "date range, subtype, amount range, employer, occupation, state, city, ZIP, address parts, "
        "committee transaction flag, out-of-state flag, and miscellaneous transaction flag."
    ),
    "supports_record_scope": True,
}

HEADERS = [
    "tran_id",
    "original_id",
    "tran_status",
    "tran_date_iso",
    "filer_id",
    "filer",
    "contributor_payee",
    "book_type",
    "subtype",
    "amount",
    "aggregate_amount",
    "transaction_direction",
    "contributor_payee_committee_id",
    "emp_name",
    "occupation",
    "city",
    "state",
    "zip5",
    "addr_line1",
    "addr_line2",
    "purpose_codes",
    "purpose_desc",
    "filed_date_iso",
    "source_line_number",
    "source_process_status",
    "is_deleted",
    "is_complete",
]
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
        <label><b>Filer ID(s)</b></label><br>
        <textarea name="filer_ids" rows="3" placeholder="20410, 19763, 19050">{filer_ids}</textarea>
        <div class="hint">Separate multiple IDs with commas, spaces, semicolons, or new lines.</div>
      </div>

      <div style="flex:1 1 320px;">
        <label><b>Filer name contains</b></label><br>
        <input type="text" name="filer_name" value="{filer_name}" style="width:100%;">
        <div class="hint">Uses normalized filer name search.</div>
      </div>

      <div style="flex:1 1 320px;">
        <label><b>Contributor / Payee contains</b></label><br>
        <input type="text" name="contributor_payee" value="{contributor}" style="width:100%;">
        <div class="hint">Uses normalized name/text search. Example: “Jeff Myers”.</div>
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

def _to_float(value) -> Optional[float]:
    try:
        if value is None or str(value).strip() == "":
            return None
        return float(value)
    except Exception:
        return None

def _to_int(value, default=None) -> Optional[int]:
    try:
        if value is None or str(value).strip() == "":
            return default
        return int(value)
    except Exception:
        return default

def _yn(value) -> Optional[int]:
    if value in ("1", 1, True):
        return 1
    if value in ("0", 0, False):
        return 0
    return None

def _build_where(form):
    f = form or {}
    clauses = []
    params: List = []

    filer_ids = parse_id_list(f.get("filer_ids", ""))
    if filer_ids:
        placeholders = ",".join("?" for _ in filer_ids)
        clauses.append(f"FILER_ID IN ({placeholders})")
        params.extend(filer_ids)

    filer_name = normalize_search_text(f.get("filer_name", ""))
    if filer_name:
        clauses.append("filer_norm LIKE ?")
        params.append(f"%{filer_name}%")

    contributor_raw = f.get("contributor_payee", "")
    contributor_name = normalize_name(contributor_raw)
    contributor_text = normalize_search_text(contributor_raw)
    if contributor_text:
        # Search both the general normalized field and the name-normalized field.
        clauses.append("(contributor_payee_norm LIKE ? OR contributor_payee_name_norm LIKE ?)")
        params.extend([f"%{contributor_text}%", f"%{contributor_name or contributor_text}%"])

    start_date = (f.get("start_date") or "").strip()
    end_date = (f.get("end_date") or "").strip()
    if start_date:
        clauses.append("tran_date_iso >= ?")
        params.append(start_date)
    if end_date:
        clauses.append("tran_date_iso <= ?")
        params.append(end_date)

    subtype = (f.get("subtype") or "").strip()
    if subtype:
        clauses.append("SUBTYPE = ?")
        params.append(subtype)

    direction = (f.get("direction") or "").strip()
    if direction:
        clauses.append("transaction_direction = ?")
        params.append(direction)

    min_amount = _to_float(f.get("min_amount"))
    max_amount = _to_float(f.get("max_amount"))
    if min_amount is not None:
        clauses.append("amount_num >= ?")
        params.append(min_amount)
    if max_amount is not None:
        clauses.append("amount_num <= ?")
        params.append(max_amount)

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
        if changed_transactions == 1:
            clauses.append(f"""
                ORIGINAL_ID IN (
                    SELECT ORIGINAL_ID
                    FROM transactions_all
                    GROUP BY ORIGINAL_ID
                    HAVING COUNT(*) > 1
                )
            """)
        else:
            clauses.append(f"""
                ORIGINAL_ID IN (
                    SELECT ORIGINAL_ID
                    FROM transactions_all
                    GROUP BY ORIGINAL_ID
                    HAVING COUNT(*) = 1
                )
            """)

    city = normalize_search_text(f.get("city", ""))
    if city:
        clauses.append("city_norm LIKE ?")
        params.append(f"%{city}%")

    z = "".join(ch for ch in (f.get("zip5") or "") if ch.isdigit())[:5]
    if z:
        clauses.append("zip5 = ?")
        params.append(z)

    employer = normalize_search_text(f.get("employer", ""))
    if employer:
        clauses.append("emp_name_norm LIKE ?")
        params.append(f"%{employer}%")

    occupation = normalize_search_text(f.get("occupation", ""))
    if occupation:
        clauses.append("occupation_norm LIKE ?")
        params.append(f"%{occupation}%")

    house_number = normalize_search_text(f.get("house_number", ""))
    if house_number:
        clauses.append("addr_house_number = ?")
        params.append(house_number)

    street_name = normalize_search_text(f.get("street_name", ""))
    if street_name:
        clauses.append("addr_street_name LIKE ?")
        params.append(f"%{street_name}%")

    purpose = normalize_search_text(f.get("purpose", ""))
    if purpose:
        clauses.append("(purpose_desc_norm LIKE ? OR EXISTS (SELECT 1 FROM purpose_codes pc WHERE pc.tran_id = transactions.TRAN_ID AND pc.purpose_code_norm LIKE ?))")
        params.extend([f"%{purpose}%", f"%{purpose}%"])

    where_sql = "WHERE " + " AND ".join(clauses) if clauses else ""
    return where_sql, params

_SQL_SELECT = """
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
FROM {transaction_source} AS transactions
"""

def _query(form) -> List[Tuple]:
    where_sql, params = _build_where(form)
    max_rows = _to_int((form or {}).get("max_rows"), 5000) or 5000
    max_rows = max(1, min(max_rows, 1048000))

    sql = (
        _SQL_SELECT.format(transaction_source=transaction_source(form))
        + "\n"
        + where_sql
        + "\nORDER BY tran_date_iso DESC, amount_num DESC, TRAN_ID DESC\nLIMIT ?"
    )
    params = params + [max_rows]

    conn = connect_ro()
    rows = conn.execute(sql, params).fetchall()

    formatted = []
    for r in rows:
        r = list(r)

        # money columns
        r[9] = fmt_money(r[9])
        r[10] = fmt_money(r[10])

        formatted.append(tuple(r))

    return formatted

def run(form):
    rows = _query(form)
    return HEADERS, rows

def export_rows(form) -> Iterable[Tuple]:
    return _query(form)
