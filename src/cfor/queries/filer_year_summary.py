# queries/filer_year_summary.py
# Year-by-year filer summary with one amount column per transaction subtype.

from typing import Iterable, List, Tuple
from cfor.common import (
    connect_ro,
    html_escape,
    normalize_search_text,
    parse_id_list,
    transaction_source,
)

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
        <label><b>Filer ID(s)</b></label><br>
        <textarea name="filer_ids" rows="3" placeholder="20410, 19763, 19050">{filer_ids}</textarea>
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
        clauses.append("SUBSTR(tran_date_iso, 1, 4) BETWEEN ? AND ?")
        params.extend([str(min_year), str(max_year)])

    where_sql = "WHERE " + " AND ".join(clauses)
    return where_sql, params


_SQL_TEMPLATE = """
WITH base AS (
    SELECT
        FILER_ID AS filer_id,
        FILER AS filer,
        SUBSTR(tran_date_iso, 1, 4) AS tran_year,
        TRAN_ID,
        tran_date_iso,
        filed_date_iso,
        SUBTYPE,
        amount_num
    FROM {transaction_source}
    {where_sql}
),

latest_name AS (
    SELECT filer_id, tran_year, filer
    FROM (
        SELECT
            filer_id,
            tran_year,
            filer,
            ROW_NUMBER() OVER (
                PARTITION BY filer_id, tran_year
                ORDER BY tran_date_iso DESC, filed_date_iso DESC, TRAN_ID DESC
            ) AS rn
        FROM base
    )
    WHERE rn = 1
),

yearly AS (
    SELECT
        filer_id,
        tran_year,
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
        SUM(CASE WHEN SUBTYPE = 'Unexpended Agent Balance' THEN amount_num ELSE 0 END) AS unexpended_agent_balance

    FROM base
    GROUP BY filer_id, tran_year
)

SELECT
    y.filer_id,
    ln.filer,
    y.tran_year,
    y.total_transactions,
    y.cash_contribution,
    y.cash_expenditure,
    y.in_kind_contribution,
    y.personal_expenditure_for_reimbursement,
    y.miscellaneous_other_receipt,
    y.miscellaneous_other_disbursement,
    y.items_sold_fair_market_value,
    y.account_payable,
    y.return_or_refund_of_contribution,
    y.refunds_and_rebates,
    y.lost_or_returned_check,
    y.loan_received_non_exempt,
    y.loan_payment_non_exempt,
    y.in_kind_forgiven_personal_expenditures,
    y.cash_balance_adjustment,
    y.loan_forgiven_non_exempt,
    y.in_kind_forgiven_account_payable,
    y.account_payable_rescinded,
    y.personal_expenditure_balance_adjustment,
    y.miscellaneous_account_receivable,
    y.loan_received_exempt,
    y.loan_payment_exempt,
    y.nonpartisan_activity,
    y.unexpended_agent_balance
FROM yearly y
LEFT JOIN latest_name ln
  ON ln.filer_id = y.filer_id
 AND ln.tran_year = y.tran_year
ORDER BY y.filer_id, y.tran_year
LIMIT ?
"""


def _query(form) -> List[Tuple]:
    where_sql, params = _build_base_filters(form)

    max_rows = _to_int((form or {}).get("max_rows"), 100000) or 100000
    max_rows = max(1, min(max_rows, 1048000))

    sql = _SQL_TEMPLATE.format(
        where_sql=where_sql,
        transaction_source=transaction_source(form),
    )
    params.append(max_rows)

    conn = connect_ro()
    rows = conn.execute(sql, params).fetchall()

    formatted = []

    for r in rows:
        r = list(r)

        # total_transactions
        r[3] = fmt_int(r[3])

        # money subtype columns
        for i in range(4, len(r)):
            r[i] = fmt_money(r[i])

        formatted.append(tuple(r))

    return formatted


def run(form):
    return HEADERS, _query(form)


def export_rows(form) -> Iterable[Tuple]:
    return _query(form)
