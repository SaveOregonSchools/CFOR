# queries/contributor_payee_search.py
# Search transactions by contributor/payee name.


from typing import Iterable, List, Tuple, Optional
import re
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



def _split_search_terms(text):
    """
    Accepts pasted lists from Excel/Sheets.
    Splits on new lines, tabs, semicolons, and pipe characters.
    Deliberately does NOT split on commas because many names may be entered as Last, First.
    """
    raw = text or ""
    parts = re.split(r"[\r\n\t;|]+", raw)
    out = []
    seen = set()

    for p in parts:
        p = p.strip()
        if not p:
            continue

        key = normalize_search_text(p)
        if not key or key in seen:
            continue

        seen.add(key)
        out.append(p)

    return out

def _loose_person_parts(name):
    """
    Builds permissive name pieces for matching:
    - normalized full text
    - first + last only, after dropping suffixes and middle initials/names
    - meaningful tokens for all-token matching
    """
    norm = normalize_search_text(name)
    if not norm:
        return "", "", []

    suffixes = {"jr", "sr", "ii", "iii", "iv", "v", "vi", "esq"}
    stop_tokens = {"and", "the"}

    tokens = [t for t in norm.split() if t and t not in stop_tokens]

    while tokens and tokens[-1] in suffixes:
        tokens.pop()

    # Drop one-letter middle initials.
    no_initials = [t for t in tokens if len(t) > 1]

    first_last = ""
    if len(no_initials) >= 2:
        first_last = f"{no_initials[0]} {no_initials[-1]}"
    elif no_initials:
        first_last = no_initials[0]

    # For token matching, keep only meaningful tokens and drop suffixes.
    meaningful_tokens = [t for t in no_initials if t not in suffixes and len(t) > 1]

    return norm, first_last, meaningful_tokens

def _loose_person_clause_for_term(term):
    """
    Returns SQL and params for broad person matching against contributor/payee fields.
    This is intentionally permissive and may overmatch.
    """
    norm, first_last, tokens = _loose_person_parts(term)

    subclauses = []
    params = []

    if norm:
        subclauses.append("(contributor_payee_norm LIKE ? OR contributor_payee_name_norm LIKE ?)")
        params.extend([f"%{norm}%", f"%{norm}%"])

    if first_last and first_last != norm:
        subclauses.append("(contributor_payee_norm LIKE ? OR contributor_payee_name_norm LIKE ?)")
        params.extend([f"%{first_last}%", f"%{first_last}%"])

    # All-token match, any order. Example:
    # "Terence W Kendrick" matches records containing both "terence" and "kendrick".
    if len(tokens) >= 2:
        token_bits = []
        for tok in tokens:
            token_bits.append("(contributor_payee_norm LIKE ? OR contributor_payee_name_norm LIKE ?)")
            params.extend([f"%{tok}%", f"%{tok}%"])
        subclauses.append("(" + " AND ".join(token_bits) + ")")

    if not subclauses:
        return None, []

    return "(" + " OR ".join(subclauses) + ")", params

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
    "key": "contributor_payee_search",
    "name": "Contributor/Payee Search",
    "description": "Find transactions by contributor/payee name with optional filer, date, amount, subtype, employer, occupation, and location filters.",
    "supports_record_scope": True,
}
HEADERS = TRANSACTION_HEADERS
META["headers"] = HEADERS

NAME_MODES = [
    ("auto", "Auto: text + name normalized"),
    ("text", "Normalized text"),
    ("name", "Normalized person/name"),
    ("loose_person", "Loose person match: first/last + tokens"),
]

def render_fields(form) -> str:
    f = form or {}
    contributor = html_escape(f.get("contributor_payee", ""))
    filer_ids = html_escape(f.get("filer_ids", ""))
    filer_name = html_escape(f.get("filer_name", ""))
    employer = html_escape(f.get("employer", ""))
    occupation = html_escape(f.get("occupation", ""))
    city = html_escape(f.get("city", ""))
    zip5 = html_escape(f.get("zip5", ""))
    start_date = html_escape(f.get("start_date", ""))
    end_date = html_escape(f.get("end_date", ""))
    min_amount = html_escape(f.get("min_amount", ""))
    max_amount = html_escape(f.get("max_amount", ""))
    max_rows = html_escape(f.get("max_rows", "5000"))

    return f"""
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <label style="flex:1 1 360px;"><b>Contributor / Payee name(s)</b><br>
        <textarea name="contributor_payee" rows="6" style="width:100%;" placeholder="One name per line, or separate with semicolons">{contributor}</textarea>
        <div class="hint">Paste a list from Excel/Sheets. Each line is treated as a separate name and matched with OR logic.</div>
      </label>
      <label><b>Search type</b><br>
        <select name="search_type" style="min-width:160px;">{_select_options(SEARCH_TYPES, f.get("search_type", "contains"))}</select>
      </label>
      <label><b>Name mode</b><br>
        <select name="name_mode" style="min-width:230px;">{_select_options(NAME_MODES, f.get("name_mode", "auto"))}</select>
      </label>
      <label>Max rows<br><input type="number" name="max_rows" value="{max_rows}" min="1" max="1048000" style="width:110px;"></label>
    </div>

    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <div style="flex:1 1 260px;"><label><b>Filer ID(s)</b></label><br>
        <textarea name="filer_ids" rows="2" placeholder="20410, 19763, 19050">{filer_ids}</textarea>
      </div>
      <label style="flex:1 1 260px;">Filer name contains<br><input type="text" name="filer_name" value="{filer_name}" style="width:100%;"></label>
      <label>Start date<br><input type="date" name="start_date" value="{start_date}"></label>
      <label>End date<br><input type="date" name="end_date" value="{end_date}"></label>
      <label>Subtype<br><select name="subtype" style="min-width:240px;">{_select_options(SUBTYPES, f.get("subtype", ""))}</select></label>
    </div>

    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <label>Direction<br><select name="direction" style="min-width:240px;">{_select_options(DIRECTIONS, f.get("direction", ""))}</select></label>
      <label>Min amount<br><input type="number" step="0.01" name="min_amount" value="{min_amount}" style="width:130px;"></label>
      <label>Max amount<br><input type="number" step="0.01" name="max_amount" value="{max_amount}" style="width:130px;"></label>
      <label>State<br><select name="state" style="min-width:120px;">{_select_options(US_STATES, (f.get("state") or "").upper())}</select></label>
      <label>City contains<br><input type="text" name="city" value="{city}" style="width:180px;"></label>
      <label>ZIP5<br><input type="text" name="zip5" value="{zip5}" maxlength="5" style="width:90px;"></label>
    </div>

    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <label>Employer contains<br><input type="text" name="employer" value="{employer}" style="width:240px;"></label>
      <label>Occupation contains<br><input type="text" name="occupation" value="{occupation}" style="width:240px;"></label>
    </div>
    """

def _query(form) -> List[Tuple]:
    f = form or {}
    clauses = []
    params: List = []

    raw = f.get("contributor_payee", "")
    search_type = f.get("search_type", "contains")
    name_mode = f.get("name_mode", "auto")
    terms = _split_search_terms(raw)

    if terms:
        name_clauses = []

        for term in terms:
            text_norm = normalize_search_text(term)
            name_norm = normalize_name(term)

            if not text_norm:
                continue

            if name_mode == "loose_person":
                loose_sql, loose_params = _loose_person_clause_for_term(term)
                if loose_sql:
                    name_clauses.append(loose_sql)
                    params.extend(loose_params)

            elif name_mode == "text":
                name_clauses.append(_search_predicate("contributor_payee_norm", search_type))
                params.append(_like_pattern(text_norm, search_type))

            elif name_mode == "name":
                name_clauses.append(_search_predicate("contributor_payee_name_norm", search_type))
                params.append(_like_pattern(name_norm or text_norm, search_type))

            else:
                name_clauses.append(
                    f"({_search_predicate('contributor_payee_norm', search_type)} "
                    f"OR {_search_predicate('contributor_payee_name_norm', search_type)})"
                )
                params.extend([
                    _like_pattern(text_norm, search_type),
                    _like_pattern(name_norm or text_norm, search_type),
                ])

        if name_clauses:
            clauses.append("(" + " OR ".join(name_clauses) + ")")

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

    employer = normalize_search_text(f.get("employer", ""))
    if employer:
        clauses.append("emp_name_norm LIKE ?")
        params.append(f"%{employer}%")

    occupation = normalize_search_text(f.get("occupation", ""))
    if occupation:
        clauses.append("occupation_norm LIKE ?")
        params.append(f"%{occupation}%")

    where_sql = "WHERE " + " AND ".join(clauses) if clauses else ""
    max_rows = max(1, min(_to_int(f.get("max_rows"), 5000) or 5000, 1048000))

    sql = (
        SQL_TRANSACTION_SELECT.format(transaction_source=transaction_source(f))
        + "\n"
        + where_sql
        + "\nORDER BY tran_date_iso DESC, amount_num DESC, TRAN_ID DESC\nLIMIT ?"
    )
    params.append(max_rows)

    conn = connect_ro()
    return _format_transaction_rows(conn.execute(sql, params).fetchall())

def run(form):
    return HEADERS, _query(form)

def export_rows(form) -> Iterable[Tuple]:
    return _query(form)
