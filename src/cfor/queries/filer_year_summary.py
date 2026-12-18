# queries/filer_year_summary.py
# Year-by-year filer summary with one amount column per transaction subtype.

from contextlib import closing
from typing import Iterable, List, Tuple

from cfor.common import (
    connect_ro,
    html_escape,
    normalize_search_text,
    parse_id_list,
    transaction_source,
)
from cfor.queries._limits import row_limit

META = {
    "key": "filer_year_summary",
    "name": "Filer Year Summary",
    "description": (
        "Shows one row per filer_id per transaction year. Uses the filer name from the latest "
        "transaction in that year and sums transaction amounts by subtype."
    ),
    "supports_record_scope": True,
}

HEADERS = [
    "filer_id",
    "filer",
    "tran_year",
    "total_transactions",
    "cash_contribution",
    "cash_expenditure",
    "in_kind_contribution",
    "personal_expenditure_for_reimbursement",
    "miscellaneous_other_receipt",
    "miscellaneous_other_disbursement",
    "items_sold_fair_market_value",
    "account_payable",
    "return_or_refund_of_contribution",
    "refunds_and_rebates",
    "lost_or_returned_check",
    "loan_received_non_exempt",
    "loan_payment_non_exempt",
    "in_kind_forgiven_personal_expenditures",
    "cash_balance_adjustment",
    "loan_forgiven_non_exempt",
    "in_kind_forgiven_account_payable",
    "account_payable_rescinded",
    "personal_expenditure_balance_adjustment",
    "miscellaneous_account_receivable",
    "loan_received_exempt",
    "loan_payment_exempt",
    "nonpartisan_activity",
    "unexpended_agent_balance",
]

META["headers"] = HEADERS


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


def _to_int(value, default=None):
    try:
        if value is None or str(value).strip() == "":
            return default
        return int(value)
    except Exception:
        return default


def render_fields(form) -> str:
    f = form or {}

    filer_ids = html_escape(f.get("filer_ids", ""))
    filer_name = html_escape(f.get("filer_name", ""))
    min_year = html_escape(f.get("min_year", ""))
    max_year = html_escape(f.get("max_year", ""))
    max_rows = html_escape(f.get("max_rows", "100000"))

    return f"""
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap;">
      <div style="flex:1 1 320px;">
        <label for="filer_ids"><b>Filer ID(s)</b></label><br>
        <textarea id="filer_ids" name="filer_ids" rows="3" placeholder="20410, 19763, 19050">{filer_ids}</textarea>
        <div class="hint">Separate multiple IDs with commas, spaces, semicolons, or new lines. Leave blank for all filers.</div>
      </div>

      <label style="flex:1 1 320px;">
        <b>Filer name contains</b><br>
        <input type="text" name="filer_name" value="{filer_name}" style="width:100%;">
        <div class="hint">Filters using normalized filer name.</div>
      </label>

      <label>
        <b>Min year</b><br>
        <input type="number" name="min_year" value="{min_year}" style="width:100px;" placeholder="2020">
      </label>

      <label>
        <b>Max year</b><br>
        <input type="number" name="max_year" value="{max_year}" style="width:100px;" placeholder="2026">
      </label>

      <label>
        <b>Max rows</b><br>
        <input type="number" name="max_rows" value="{max_rows}" min="1" max="1048000" style="width:110px;">
      </label>
    </div>

    <div class="hint">
      Amount columns are summed by transaction subtype. The filer name shown is the latest filer name used for that filer_id in that year.
    </div>
    """


def _build_base_filters(form):
    f = form or {}
    clauses = ["tran_date_iso IS NOT NULL"]
    params: List = []

    ids = parse_id_list(f.get("filer_ids", ""))
    if ids:
        placeholders = ",".join("?" for _ in ids)
        clauses.append(f"FILER_ID IN ({placeholders})")
        params.extend(ids)

    name = normalize_search_text(f.get("filer_name", ""))
    if name:
        clauses.append("filer_norm LIKE ?")
        params.append(f"%{name}%")

    min_year = _to_int(f.get("min_year"))
    max_year = _to_int(f.get("max_year"))

    if min_year and not max_year:
        max_year = min_year
    elif max_year and not min_year:
        min_year = max_year

    if min_year and max_year and min_year > max_year:
        min_year, max_year = max_year, min_year

    if min_year is not None and max_year is not None:
        if 1000 <= min_year <= max_year < 9999:
            # Let SQLite seek to the year range in the date index. ISO dates
            # and timestamps for the last day both precede the next year.
            clauses.append("tran_date_iso >= ? AND tran_date_iso < ?")
            params.extend([str(min_year), str(max_year + 1)])
        else:
            clauses.append("SUBSTR(tran_date_iso, 1, 4) BETWEEN ? AND ?")
            params.extend([str(min_year), str(max_year)])

    where_sql = "WHERE " + " AND ".join(clauses)
    return where_sql, params


# SQLite takes unaggregated columns from the row supplying a single MAX().
# This selects the latest filer while summing each group in the same scan.
# The sort key preserves the previous descending order of ISO date, filing
# timestamp and TEXT transaction ID. CHAR(1) sorts before any ISO character
# (including the space before a time), and '+' sorts non-NULLs after NULLs.
# A NULL ID previously had no matching name in the equality join.
_SQL_TEMPLATE = """
    SELECT
        FILER_ID AS filer_id,
        CASE WHEN FILER_ID IS NOT NULL THEN FILER END AS filer,
        SUBSTR(tran_date_iso, 1, 4) AS tran_year,
        COUNT(*) AS total_transactions,

        SUM(CASE WHEN SUBTYPE = 'Cash Contribution' THEN amount_num ELSE 0 END) AS cash_contribution,
        SUM(CASE WHEN SUBTYPE = 'Cash Expenditure' THEN amount_num ELSE 0 END) AS cash_expenditure,
        SUM(CASE WHEN SUBTYPE = 'In-Kind Contribution' THEN amount_num ELSE 0 END) AS in_kind_contribution,
        SUM(CASE WHEN SUBTYPE = 'Personal Expenditure for Reimbursement' THEN amount_num ELSE 0 END) AS personal_expenditure_for_reimbursement,
        SUM(CASE WHEN SUBTYPE = 'Miscellaneous Other Receipt' THEN amount_num ELSE 0 END) AS miscellaneous_other_receipt,
        SUM(CASE WHEN SUBTYPE = 'Miscellaneous Other Disbursement' THEN amount_num ELSE 0 END) AS miscellaneous_other_disbursement,
        SUM(CASE WHEN SUBTYPE = 'Items Sold at Fair Market Value' THEN amount_num ELSE 0 END) AS items_sold_fair_market_value,
        SUM(CASE WHEN SUBTYPE = 'Account Payable' THEN amount_num ELSE 0 END) AS account_payable,
        SUM(CASE WHEN SUBTYPE = 'Return or Refund of Contribution' THEN amount_num ELSE 0 END) AS return_or_refund_of_contribution,
        SUM(CASE WHEN SUBTYPE = 'Refunds and Rebates' THEN amount_num ELSE 0 END) AS refunds_and_rebates,
        SUM(CASE WHEN SUBTYPE = 'Lost or Returned Check' THEN amount_num ELSE 0 END) AS lost_or_returned_check,
        SUM(CASE WHEN SUBTYPE = 'Loan Received (Non-Exempt)' THEN amount_num ELSE 0 END) AS loan_received_non_exempt,
        SUM(CASE WHEN SUBTYPE = 'Loan Payment (Non-Exempt)' THEN amount_num ELSE 0 END) AS loan_payment_non_exempt,
        SUM(CASE WHEN SUBTYPE = 'In-Kind/Forgiven Personal Expenditures' THEN amount_num ELSE 0 END) AS in_kind_forgiven_personal_expenditures,
        SUM(CASE WHEN SUBTYPE = 'Cash Balance Adjustment' THEN amount_num ELSE 0 END) AS cash_balance_adjustment,
        SUM(CASE WHEN SUBTYPE = 'Loan Forgiven (Non-Exempt)' THEN amount_num ELSE 0 END) AS loan_forgiven_non_exempt,
        SUM(CASE WHEN SUBTYPE = 'In-Kind/Forgiven Account Payable' THEN amount_num ELSE 0 END) AS in_kind_forgiven_account_payable,
        SUM(CASE WHEN SUBTYPE = 'Account Payable Rescinded' THEN amount_num ELSE 0 END) AS account_payable_rescinded,
        SUM(CASE WHEN SUBTYPE = 'Personal Expenditure Balance Adjustment' THEN amount_num ELSE 0 END) AS personal_expenditure_balance_adjustment,
        SUM(CASE WHEN SUBTYPE = 'Miscellaneous Account Receivable' THEN amount_num ELSE 0 END) AS miscellaneous_account_receivable,
        SUM(CASE WHEN SUBTYPE = 'Loan Received (Exempt)' THEN amount_num ELSE 0 END) AS loan_received_exempt,
        SUM(CASE WHEN SUBTYPE = 'Loan Payment (Exempt)' THEN amount_num ELSE 0 END) AS loan_payment_exempt,
        SUM(CASE WHEN SUBTYPE = 'Nonpartisan Activity' THEN amount_num ELSE 0 END) AS nonpartisan_activity,
        SUM(CASE WHEN SUBTYPE = 'Unexpended Agent Balance' THEN amount_num ELSE 0 END) AS unexpended_agent_balance,
        MAX(tran_date_iso || CHAR(1) || COALESCE('+' || filed_date_iso, '')
            || CHAR(1) || COALESCE('+' || TRAN_ID, '')) AS latest_key
    FROM {transaction_source}
    {where_sql}
    GROUP BY filer_id, tran_year
    ORDER BY filer_id, tran_year
    LIMIT ?
"""


def _group_filters(conn, form):
    where_sql, params = _build_base_filters(form)
    if params or not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'index' "
        "AND tbl_name = 'transactions_all' AND name = 'idx_filer_id'"
    ).fetchone():
        yield where_sql, params
        return

    # Without any filters SQLite would sort the entire ledger for GROUP BY
    # before returning even one row. Enumerate ranges from the narrow filer
    # index in result order. Each group belongs to a single range, and only
    # the actual aggregate reads amounts and names from the requested scope.
    ids = conn.execute("SELECT DISTINCT FILER_ID FROM transactions_all ORDER BY FILER_ID")
    while batch := ids.fetchmany(32):
        if batch[0][0] is None:
            yield where_sql + " AND FILER_ID IS NULL", []
            batch = batch[1:]
        if batch:
            yield where_sql + " AND FILER_ID BETWEEN ? AND ?", [batch[0][0], batch[-1][0]]


def _iter_rows(form, limit=None) -> Iterable[Tuple]:
    remaining = row_limit(form, limit, default=100000)
    source = transaction_source(form)
    with closing(connect_ro()) as conn:
        for where_sql, params in _group_filters(conn, form):
            sql = _SQL_TEMPLATE.format(where_sql=where_sql, transaction_source=source)
            for row in conn.execute(sql, [*params, remaining]):
                # The final sort key is internal and never included in output.
                yield (*row[:3], fmt_int(row[3]), *map(fmt_money, row[4:-1]))
                remaining -= 1
                if not remaining:
                    return


def _query(form, limit=None) -> List[Tuple]:
    return list(_iter_rows(form, limit))


def run(form):
    return HEADERS, _query(form)


def preview(form, limit):
    return HEADERS, _query(form, limit)


def export_rows(form) -> Iterable[Tuple]:
    return _iter_rows(form)
