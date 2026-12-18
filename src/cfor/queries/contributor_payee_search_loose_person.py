# queries/contributor_payee_search.py
# Search transactions by contributor/payee name.


import re
from typing import Iterable, List, Tuple

from cfor.common import connect_ro, html_escape, normalize_name, normalize_search_text
from cfor.queries._transaction_search import (
    TRANSACTION_HEADERS,
    add_filer_date_amount_filters,
    like_predicate,
    transaction_rows,
)

US_STATES = ["","AL","AK","AZ","AR","CA","CO","CT","DE","DC","FL","GA","HI","ID","IL","IN","IA","KS","KY","LA","ME","MD","MA","MI","MN","MS","MO","MT","NE","NV","NH","NJ","NM","NY","NC","ND","OH","OK","OR","PA","RI","SC","SD","TN","TX","UT","VT","VA","WA","WV","WI","WY"]

SUBTYPES = ["","Cash Contribution","Cash Expenditure","In-Kind Contribution","Personal Expenditure for Reimbursement","Miscellaneous Other Receipt","Miscellaneous Other Disbursement","Items Sold at Fair Market Value","Account Payable","Return or Refund of Contribution","Refunds and Rebates","Loan Received (Non-Exempt)","Loan Payment (Non-Exempt)","Cash Balance Adjustment"]

DIRECTIONS = [("", "(Any)"), ("money_in", "Money in / contributions / receipts"), ("money_out", "Money out / expenditures / disbursements"), ("adjustment", "Adjustments"), ("other", "Other")]

SEARCH_TYPES = [("contains","Contains"),("starts_with","Starts with"),("ends_with","Ends with"),("exact","Exact match")]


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


def _like_pattern(search_text, search_type):
    if search_type == "starts_with":
        return f"{search_text}%"
    if search_type == "ends_with":
        return f"%{search_text}"
    if search_type == "exact":
        return search_text
    return f"%{search_text}%"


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


def _loose_candidate_patterns(terms):
    """Choose one token required by every alternative for each pasted name."""
    patterns = []
    for term in terms:
        norm, first_last, tokens = _loose_person_parts(term)
        required = set(norm.split())
        if first_last:
            required.intersection_update(first_last.split())
        if len(tokens) >= 2:
            required.intersection_update(tokens)
        token = max(required, key=lambda t: (len(t), t), default="")
        if len(token) < 3:
            # Short or missing shared tokens cannot narrow the search reliably.
            return []
        patterns.append(f"%{token}%")
    return list(dict.fromkeys(patterns))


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
      <div style="flex:1 1 260px;"><label for="filer_ids"><b>Filer ID(s)</b></label><br>
        <textarea id="filer_ids" name="filer_ids" rows="2" placeholder="20410, 19763, 19050">{filer_ids}</textarea>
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


def _build_where(form, *, indexed=False):
    f = form or {}
    clauses = []
    params: List = []

    raw = f.get("contributor_payee", "")
    search_type = f.get("search_type", "contains")
    name_mode = f.get("name_mode", "auto")
    terms = _split_search_terms(raw)

    if terms:
        name_clauses = []
        if name_mode == "loose_person":
            # Restrict candidate rows via the two covering indexes first.
            # The original full expression still decides every match.
            patterns = _loose_candidate_patterns(terms) if indexed else []
            if patterns:
                clauses.append(
                    f"({like_predicate('contributor_payee_norm', indexed, len(patterns))} OR "
                    f"{like_predicate('contributor_payee_name_norm', indexed, len(patterns))})"
                )
                params.extend(patterns * 2)
            for term in terms:
                loose_sql, loose_params = _loose_person_clause_for_term(term)
                if loose_sql:
                    name_clauses.append(loose_sql)
                    params.extend(loose_params)
        else:
            # Group by column so each normalized index is visited only once,
            # regardless of how many search terms the user pasted.
            texts = [normalize_search_text(term) for term in terms]
            columns = {}
            if name_mode != "name":
                columns["contributor_payee_norm"] = texts
            if name_mode != "text":
                columns["contributor_payee_name_norm"] = [normalize_name(text) or text for text in texts]
            for column, values in columns.items():
                if search_type == "exact":
                    name_clauses.append(f"{column} IN (" + ",".join("?" for _ in values) + ")")
                else:
                    name_clauses.append(like_predicate(column, indexed, len(values)))
                params.extend(_like_pattern(value, search_type) for value in values)

        if name_clauses:
            clauses.append("(" + " OR ".join(name_clauses) + ")")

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

    employer = normalize_search_text(f.get("employer", ""))
    if employer:
        clauses.append(like_predicate("emp_name_norm", indexed))
        params.append(f"%{employer}%")

    occupation = normalize_search_text(f.get("occupation", ""))
    if occupation:
        clauses.append(like_predicate("occupation_norm", indexed))
        params.append(f"%{occupation}%")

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
