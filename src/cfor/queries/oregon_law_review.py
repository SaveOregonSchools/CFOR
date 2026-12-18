"""Cited Oregon campaign-finance law review using currently available fields."""

from __future__ import annotations

import sqlite3
from typing import Iterable, List, Tuple

from cfor.common import connect_ro, html_escape, parse_id_list
from cfor.legal_rules import (
    active_oregon_law_rules,
    citation_links_html,
    citation_text,
    deferred_oregon_law_rules,
    load_oregon_law_ruleset,
    oregon_law_rule,
)
from cfor.queries._filing_history import current_cte, filing_cte, timing_description
from cfor.review_store import all_excluded_ids, review_action_html


RULESET = load_oregon_law_ruleset()

META = {
    "key": "oregon_law_review",
    "name": "Oregon Law Review",
    "description": (
        "Apply versioned, cited Oregon campaign-finance reporting and disclosure "
        "criteria that can be evaluated from the current public export. Results "
        "are research leads and explicitly identify missing facts and limitations."
    ),
    "trusted_html_columns": ["citation", "review_action"],
}

HEADERS = [
    "ruleset_version",
    "result_state",
    "severity",
    "rule_id",
    "rule_name",
    "observation_level",
    "transaction_date",
    "filer_name",
    "filer_id",
    "transaction_id",
    "counterparty",
    "subtype",
    "amount",
    "calendar_year_aggregate",
    "recorded_filed_date",
    "recorded_due_date",
    "fields_to_review",
    "evidence_summary",
    "citation",
    "limitations",
    "finding_id",
    "review_action",
]
META["headers"] = HEADERS


def _rule_options(selected: str) -> str:
    values = [("all", "All actionable current-data rules")]
    values.extend((rule["rule_id"], rule["name"]) for rule in active_oregon_law_rules())
    return "".join(
        f'<option value="{html_escape(value)}"'
        f'{" selected" if value == selected else ""}>'
        f'{html_escape(label)}</option>'
        for value, label in values
    )


def _deferred_rules_html() -> str:
    items = []
    for rule in deferred_oregon_law_rules():
        items.append(
            "<li><b>"
            + html_escape(rule["name"])
            + ":</b> "
            + html_escape(rule["deferred_reason"])
            + " <span class=\"case-meta\">("
            + html_escape(citation_text(rule))
            + ")</span></li>"
        )
    return "".join(items)


def render_fields(form) -> str:
    f = form or {}
    selected = f.get("rule_id", "all")
    return f"""
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap; align-items:end;">
      <label style="flex:1 1 250px;"><b>Filer ID(s)</b><br>
        <input name="filer_ids" value="{html_escape(f.get('filer_ids', ''))}" required placeholder="Required; comma-separated" style="width:100%;">
      </label>
      <label style="flex:1 1 360px;">Oregon-law rule<br>
        <select name="rule_id" style="width:100%;">{_rule_options(selected)}</select>
      </label>
      <label>Transaction start<br><input type="date" name="start_date" value="{html_escape(f.get('start_date', RULESET['supported_transaction_start']))}"></label>
      <label>Transaction end<br><input type="date" name="end_date" value="{html_escape(f.get('end_date', RULESET['supported_transaction_end']))}"></label>
    </div>
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap; align-items:end;">
      <label>Minimum hours after recorded due date<br>
        <input type="number" name="min_late_hours" value="{html_escape(f.get('min_late_hours', '0.1'))}" min="0.1" max="120000" step="0.1" style="width:140px;">
      </label>
      <label>Maximum results<br>
        <input type="number" name="max_rows" value="{html_escape(f.get('max_rows', '500'))}" min="1" max="5000" style="width:110px;">
      </label>
    </div>
    <div class="report-note">
      <b>Ruleset {html_escape(RULESET['version'])}:</b>
      supported transaction period {html_escape(RULESET['supported_transaction_start'])}
      through {html_escape(RULESET['supported_transaction_end'])}; verified
      {html_escape(RULESET['verified_on'])}. {html_escape(RULESET['disclaimer'])}
    </div>
    <p class="hint">
      “All actionable” runs rules that can produce a field-level review lead.
      It skips rows without a reported annual aggregate in the two detail checks
      and omits amendments with no verified original in the timing check.
      Select those rules directly to see uncertain records.
      The in-kind cross-report rule is targeted and must be selected directly
      because an unmatched public record is classified as “cannot evaluate.”
    </p>
    <details class="panel"><summary><b>Rules waiting for additional data</b></summary>
      <ul>{_deferred_rules_html()}</ul>
    </details>
    """


def _to_int(value, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value or default)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, min(parsed, maximum))


def _to_float(value, default: float, minimum: float, maximum: float) -> float:
    try:
        parsed = float(value if value not in (None, "") else default)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, min(parsed, maximum))


def _options(form) -> dict:
    f = form or {}
    filer_ids = parse_id_list(f.get("filer_ids", ""))
    if not filer_ids:
        raise ValueError("At least one Filer ID is required.")
    active_ids = {rule["rule_id"] for rule in active_oregon_law_rules()}
    rule_id = f.get("rule_id", "all")
    if rule_id not in active_ids | {"all"}:
        rule_id = "all"
    start_date = (f.get("start_date") or RULESET["supported_transaction_start"]).strip()
    end_date = (f.get("end_date") or RULESET["supported_transaction_end"]).strip()
    start_date = max(start_date, RULESET["supported_transaction_start"])
    end_date = min(end_date, RULESET["supported_transaction_end"])
    if start_date > end_date:
        raise ValueError(
            "The selected dates do not overlap this ruleset’s supported period "
            f"({RULESET['supported_transaction_start']} through "
            f"{RULESET['supported_transaction_end']})."
        )
    return {
        "filer_ids": filer_ids,
        "rule_id": rule_id,
        "start_date": start_date,
        "end_date": end_date,
        "min_late_hours": _to_float(f.get("min_late_hours"), 0.1, 0.1, 120000),
        "max_rows": _to_int(f.get("max_rows"), 500, 1, 5000),
    }


def _record(row, **extra) -> dict:
    value = {
        "transaction_date": row["tran_date_iso"] or "",
        "filer_name": row["FILER"] or "",
        "filer_id": row["FILER_ID"] or "",
        "transaction_id": row["TRAN_ID"] or "",
        "counterparty": row["CONTRIBUTOR_PAYEE"] or "",
        "counterparty_committee_id": row["CONTRIBUTOR_PAYEE_COMMITTEE_ID"] or "",
        "subtype": row["SUBTYPE"] or "",
        "amount": row["amount_num"],
        "aggregate_amount": row["aggregate_amount_num"],
        "filed_date": str(row["filed_date_iso"] or "")[:19],
        "due_date": str(row["due_date_iso"] or "")[:19],
    }
    value.update(extra)
    return value


def _late_filing_rows(conn: sqlite3.Connection, options: dict) -> list[dict]:
    cte, params = filing_cte(conn, options)
    rows = conn.execute(
        cte + """
        SELECT *, 24.0 * delay_days AS hours_late
        FROM timing
        WHERE 24.0 * delay_days >= ?
          AND (original_known OR ?)
          AND (prior_id IS NULL OR prior_date BETWEEN ? AND ?)
        ORDER BY original_known DESC, hours_late DESC, ABS(amount_num) DESC, TRAN_ID
        LIMIT ?
        """,
        [*params, options["min_late_hours"], options["rule_id"] != "all",
         RULESET["supported_transaction_start"], RULESET["supported_transaction_end"],
         options["max_rows"] * 3 + len(options.get("excluded", ()))],
    ).fetchall()
    output = []
    for row in rows:
        hours = float(row["hours_late"])
        known = bool(row["original_known"])
        severity = "high_attention" if hours >= 24 * 180 else (
            "attention" if hours >= 24 * 30 else "review"
        )
        output.append(
            _record(
                row,
                rule_id="or_recorded_filing_after_due",
                result_state="potential_issue" if known else "additional_facts_needed",
                severity=severity if known else "review",
                fields_to_review="filing timing" if known else "original filing history",
                evidence_ids=row["evidence_ids"],
                filed_date=str(row["report_filed"])[:19],
                due_date=str(row["report_due"])[:19],
                evidence_summary=(
                    f"{timing_description(row)} Recorded due date {str(row['report_due'])[:19]} "
                    f"and filing date {str(row['report_filed'])[:19]} are approximately "
                    f"{hours:,.1f} hours apart."
                ),
            )
        )
    return output


def _detail_amount(row: sqlite3.Row) -> str:
    if row["aggregate_amount_num"] is None:
        return (
            f"The annual aggregate is missing. The single {row['SUBTYPE']} amount "
            f"is ${float(row['amount_num']):,.2f}. Verify whether this rule applies "
            f"to this subtype. The export contains a record"
        )
    return f"The export records calendar-year aggregate ${float(row['aggregate_amount_num']):,.2f}"


def _contributor_detail_rows(conn: sqlite3.Connection, options: dict) -> list[dict]:
    cte, params = current_cte(conn, options)
    params.append(options["rule_id"] != "all")
    params.append(options["max_rows"] * 3 + len(options.get("excluded", ())))
    rows = conn.execute(
        cte
        + """
        SELECT *
        FROM current_rows
        WHERE transaction_direction = 'money_in'
          AND (aggregate_amount_num > 100 OR (? AND aggregate_amount_num IS NULL AND amount_num > 100))
          AND COALESCE(CONTRIBUTOR_PAYEE, '') NOT LIKE 'Miscellaneous%$100%'
          AND COALESCE(CONTRIBUTOR_PAYEE, '') NOT LIKE 'Miscellaneous%under $100%'
          AND (
              NULLIF(TRIM(CONTRIBUTOR_PAYEE), '') IS NULL
              OR NULLIF(TRIM(ADDR_LINE1), '') IS NULL
              OR NULLIF(TRIM(CITY), '') IS NULL
              OR NULLIF(TRIM(STATE), '') IS NULL
              OR (
                  BOOK_TYPE IN (
                      'Individual', 'Candidate & Immediate Family',
                      'Candidate''s Immediate Family'
                  )
                  AND COALESCE(NOT_EMPLOYED, '') <> 'Y'
                  AND (
                      NULLIF(TRIM(OCCPTN_TXT), '') IS NULL
                      OR (
                          COALESCE(SELF_EMPLOYED, '') <> 'Y'
                          AND (
                              NULLIF(TRIM(EMP_NAME), '') IS NULL
                              OR NULLIF(TRIM(EMP_CITY), '') IS NULL
                              OR NULLIF(TRIM(EMP_STATE), '') IS NULL
                          )
                      )
                  )
              )
          )
        ORDER BY aggregate_amount_num DESC, amount_num DESC, tran_date_iso DESC, TRAN_ID
        LIMIT ?
        """,
        params,
    ).fetchall()
    output = []
    for row in rows:
        missing = []
        if not str(row["CONTRIBUTOR_PAYEE"] or "").strip():
            missing.append("contributor name")
        if not str(row["ADDR_LINE1"] or "").strip():
            missing.append("street address")
        if not str(row["CITY"] or "").strip():
            missing.append("city")
        if not str(row["STATE"] or "").strip():
            missing.append("state")
        individual = row["BOOK_TYPE"] in {
            "Individual", "Candidate & Immediate Family", "Candidate's Immediate Family"
        }
        occupation_missing = (
            individual
            and not str(row["OCCPTN_TXT"] or "").strip()
            and str(row["NOT_EMPLOYED"] or "") != "Y"
        )
        if occupation_missing:
            missing.append("occupation or not-employed indicator")
        employer_required = (
            individual
            and str(row["NOT_EMPLOYED"] or "") != "Y"
            and str(row["SELF_EMPLOYED"] or "") != "Y"
        )
        if employer_required and not str(row["EMP_NAME"] or "").strip():
            missing.append("employer name")
        if employer_required and not str(row["EMP_CITY"] or "").strip():
            missing.append("employer city")
        if employer_required and not str(row["EMP_STATE"] or "").strip():
            missing.append("employer state")
        only_employment = all(
            field in {
                "occupation or not-employed indicator",
                "employer name",
                "employer city",
                "employer state",
            }
            for field in missing
        )
        output.append(
            _record(
                row,
                rule_id="or_contributor_detail_over_100",
                result_state=(
                    "additional_facts_needed" if only_employment or row["aggregate_amount_num"] is None
                    else "potential_issue"
                ),
                severity="review" if only_employment or row["aggregate_amount_num"] is None else "attention",
                fields_to_review=", ".join(missing),
                evidence_summary=(
                    f"{_detail_amount(row)} "
                    f"for {row['CONTRIBUTOR_PAYEE'] or '(blank contributor)'} and "
                    f"does not populate: {', '.join(missing)}. Book type is "
                    f"{row['BOOK_TYPE'] or '(blank)'}."
                ),
            )
        )
    return output


def _payee_detail_rows(conn: sqlite3.Connection, options: dict) -> list[dict]:
    cte, params = current_cte(conn, options)
    params.append(options["rule_id"] != "all")
    params.append(options["max_rows"] * 3 + len(options.get("excluded", ())))
    rows = conn.execute(
        cte
        + """
        SELECT *
        FROM current_rows
        WHERE transaction_direction = 'money_out'
          AND (aggregate_amount_num > 100 OR (? AND aggregate_amount_num IS NULL AND amount_num > 100))
          AND COALESCE(CONTRIBUTOR_PAYEE, '') NOT LIKE 'Miscellaneous%$100%'
          AND COALESCE(CONTRIBUTOR_PAYEE, '') NOT LIKE 'Miscellaneous%under $100%'
          AND (
              NULLIF(TRIM(CONTRIBUTOR_PAYEE), '') IS NULL
              OR (
                  NULLIF(TRIM(CITY), '') IS NULL
                  AND NULLIF(TRIM(COUNTY), '') IS NULL
              )
              OR NULLIF(TRIM(STATE), '') IS NULL
              OR (
                  NULLIF(TRIM(PURPOSE_CODES), '') IS NULL
                  AND NULLIF(TRIM(PURP_DESC), '') IS NULL
              )
          )
        ORDER BY aggregate_amount_num DESC, amount_num DESC, tran_date_iso DESC, TRAN_ID
        LIMIT ?
        """,
        params,
    ).fetchall()
    output = []
    for row in rows:
        missing = []
        if not str(row["CONTRIBUTOR_PAYEE"] or "").strip():
            missing.append("payee name")
        if not str(row["CITY"] or "").strip() and not str(row["COUNTY"] or "").strip():
            missing.append("city or county")
        if not str(row["STATE"] or "").strip():
            missing.append("state")
        if not str(row["PURPOSE_CODES"] or "").strip() and not str(row["PURP_DESC"] or "").strip():
            missing.append("purpose or description")
        output.append(
            _record(
                row,
                rule_id="or_payee_detail_over_100",
                result_state="additional_facts_needed" if row["aggregate_amount_num"] is None else "potential_issue",
                severity="attention" if len(missing) >= 2 and row["aggregate_amount_num"] is not None else "review",
                fields_to_review=", ".join(missing),
                evidence_summary=(
                    f"{_detail_amount(row)} "
                    f"for payee {row['CONTRIBUTOR_PAYEE'] or '(blank payee)'} and "
                    f"does not populate: {', '.join(missing)}."
                ),
            )
        )
    return output


def _description_rows(conn: sqlite3.Connection, options: dict) -> list[dict]:
    cte, params = current_cte(conn, options)
    params.append(options["max_rows"] * 3 + len(options.get("excluded", ())))
    rows = conn.execute(
        cte
        + """
        SELECT *
        FROM current_rows
        WHERE NULLIF(TRIM(PURP_DESC), '') IS NULL
          AND (
              PURPOSE_CODES LIKE '%(need description)%'
              OR PURPOSE_CODES LIKE '%Public Office Holder Expenses%'
              OR SUBTYPE IN (
                  'Miscellaneous Other Disbursement',
                  'Cash Balance Adjustment',
                  'Personal Expenditure Balance Adjustment'
              )
              OR (
                  SUBTYPE = 'In-Kind Contribution'
                  AND NULLIF(TRIM(PURPOSE_CODES), '') IS NULL
              )
          )
        ORDER BY ABS(COALESCE(amount_num, 0)) DESC, tran_date_iso DESC
        LIMIT ?
        """,
        params,
    ).fetchall()
    output = []
    for row in rows:
        reason = (
            row["PURPOSE_CODES"]
            or row["SUBTYPE"]
            or "transaction classification"
        )
        output.append(
            _record(
                row,
                rule_id="or_required_description_missing",
                result_state="potential_issue",
                severity="attention",
                fields_to_review="description",
                evidence_summary=(
                    f"Transaction {row['TRAN_ID']} uses {reason!r}; the public "
                    "PURP_DESC field is blank."
                ),
            )
        )
    return output


def _loan_rows(conn: sqlite3.Connection, options: dict) -> list[dict]:
    cte, params = current_cte(conn, options)
    params.append(options["max_rows"] * 3 + len(options.get("excluded", ())))
    rows = conn.execute(
        cte
        + """
        SELECT *
        FROM current_rows
        WHERE SUBTYPE LIKE 'Loan Received%'
          AND (
              NULLIF(TRIM(CONTRIBUTOR_PAYEE), '') IS NULL
              OR NULLIF(TRIM(INTRST_RATE), '') IS NULL
              OR NULLIF(TRIM(PYMT_SCHED_TXT), '') IS NULL
          )
        ORDER BY ABS(COALESCE(amount_num, 0)) DESC, tran_date_iso DESC
        LIMIT ?
        """,
        params,
    ).fetchall()
    output = []
    for row in rows:
        missing = []
        if not str(row["CONTRIBUTOR_PAYEE"] or "").strip():
            missing.append("lender name")
        if not str(row["INTRST_RATE"] or "").strip():
            missing.append("interest rate")
        if not str(row["PYMT_SCHED_TXT"] or "").strip():
            missing.append("repayment schedule")
        output.append(
            _record(
                row,
                rule_id="or_loan_terms_missing",
                result_state="potential_issue",
                severity="attention",
                fields_to_review=", ".join(missing),
                evidence_summary=(
                    f"{row['SUBTYPE']} transaction {row['TRAN_ID']} for "
                    f"${float(row['amount_num'] or 0):,.2f} does not populate: "
                    f"{', '.join(missing)}."
                ),
            )
        )
    return output


def _in_kind_rows(conn: sqlite3.Connection, options: dict) -> list[dict]:
    cte, params = current_cte(conn, options)
    params.append(options["max_rows"] * 3 + len(options.get("excluded", ())))
    columns = {row[1].lower() for row in conn.execute("PRAGMA table_info(committee_money_edges)")}
    if not columns:
        raise ValueError("The committee ledger is unavailable for the in-kind comparison.")
    subtype = "e.subtype" if "subtype" in columns else "NULL"
    rows = conn.execute(
        cte + f"""
        SELECT rt.*,
               MAX(e.transaction_id = rt.TRAN_ID) AS own_present,
               COUNT(e.transaction_id) AS group_size,
               SUM(e.reporter_role = 'source') AS source_count,
               MAX(CASE WHEN e.reporter_role = 'source' THEN e.transaction_id END) AS other_id,
               MAX(CASE WHEN e.reporter_role = 'source' THEN {subtype} END) AS other_subtype
        FROM current_rows AS rt
        LEFT JOIN committee_money_edges AS e
          ON e.source_committee_id = rt.CONTRIBUTOR_PAYEE_COMMITTEE_ID
         AND e.target_committee_id = rt.FILER_ID
         AND e.transaction_date = rt.tran_date_iso
         AND ABS(e.amount - rt.amount_num) < 0.005
        WHERE rt.SUBTYPE = 'In-Kind Contribution'
          AND NULLIF(TRIM(rt.CONTRIBUTOR_PAYEE_COMMITTEE_ID), '') IS NOT NULL
        GROUP BY rt.TRAN_ID
        ORDER BY rt.tran_date_iso DESC, ABS(COALESCE(rt.amount_num, 0)) DESC, rt.TRAN_ID
        LIMIT ?
        """,
        params,
    ).fetchall()
    output = []
    for row in rows:
        evidence_ids = row["TRAN_ID"]
        if row["source_count"] and (
            not row["own_present"] or row["group_size"] != 2 or row["source_count"] != 1
        ):
            state = "cannot_evaluate"
            fields = "competing reports or missing association"
            summary = (
                f"Transaction {row['TRAN_ID']} has no unique pairing among "
                f"{row['group_size']} same-date, same-amount committee records."
            )
        elif row["source_count"]:
            other_subtype = row["other_subtype"]
            different = other_subtype and "in-kind" not in other_subtype.casefold()
            state = "cannot_evaluate" if different else "appears_consistent"
            fields = "transaction association and subtype"
            if not different:
                evidence_ids = f"{row['TRAN_ID']},{row['other_id']}"
            summary = (
                f"Transaction {row['TRAN_ID']} has the same date and amount as "
                f"source report {row['other_id']} ({other_subtype or 'subtype unavailable'}). "
                "The public fields do not establish an association."
            )
        else:
            state = "cannot_evaluate"
            fields = "transaction association and originating expenditure"
            summary = (
                f"Transaction {row['TRAN_ID']} identifies committee "
                f"{row['CONTRIBUTOR_PAYEE_COMMITTEE_ID']} as the in-kind source, "
                "but CFOR cannot locate an exact same-date, same-amount public "
                "committee-money mirror. The export does not expose enough "
                "association data to characterize that absence as an issue."
            )
        output.append(
            _record(
                row,
                rule_id="or_in_kind_cross_report",
                evidence_ids=evidence_ids,
                result_state=state,
                severity="information",
                fields_to_review=fields,
                evidence_summary=summary,
            )
        )
    return output


RUNNERS = {
    "or_recorded_filing_after_due": _late_filing_rows,
    "or_contributor_detail_over_100": _contributor_detail_rows,
    "or_payee_detail_over_100": _payee_detail_rows,
    "or_required_description_missing": _description_rows,
    "or_loan_terms_missing": _loan_rows,
    "or_in_kind_cross_report": _in_kind_rows,
}


def _format(raw_rows: list[dict], options: dict) -> List[Tuple]:
    output = []
    state_order = {
        "potential_issue": 0, "additional_facts_needed": 1, "cannot_evaluate": 2,
        "appears_consistent": 3, "not_applicable": 4,
    }
    severity_order = {"high_attention": 0, "attention": 1, "review": 2, "information": 3}
    # Preserve each rule's numeric priority within tiers. Build citation links
    # and save forms only for candidates that can reach the visible results.
    raw_rows.sort(key=lambda row: (
        state_order[row["result_state"]], severity_order.get(row["severity"], 9), row["rule_id"]
    ))
    for row in raw_rows:
        rule = oregon_law_rule(row["rule_id"])
        committee_ids = [row["filer_id"]]
        if row.get("counterparty_committee_id"):
            committee_ids.append(row["counterparty_committee_id"])
        score = {
            "potential_issue": 75,
            "additional_facts_needed": 55,
            "cannot_evaluate": 30,
            "appears_consistent": 10,
            "not_applicable": 0,
        }[row["result_state"]]
        if row["severity"] == "high_attention":
            score = max(score, 90)
        elif row["severity"] == "attention":
            score = max(score, 75)
        explanation = (
            f"{row['evidence_summary']} Result: "
            f"{row['result_state'].replace('_', ' ')}. "
            f"Limit: {rule['limitations']}"
        )
        payload = {
            "pattern_type": f"Oregon law review: {rule['name']}",
            "first_date": row["transaction_date"],
            "last_date": row["transaction_date"],
            "committee_ids": ", ".join(value for value in committee_ids if value),
            "transaction_ids": row.get("evidence_ids", row["transaction_id"]),
            "review_method": "original-filing-v2",
            "explanation": explanation,
            "interest_score": score,
            "rule_id": row["rule_id"],
            "ruleset_version": RULESET["version"],
            "result_state": row["result_state"],
            "citation": citation_text(rule),
        }
        finding_id, action = review_action_html(META["key"], payload)
        if finding_id in options.get("excluded", ()):
            continue
        output.append(
            (
                RULESET["version"],
                row["result_state"],
                row["severity"],
                row["rule_id"],
                rule["name"],
                rule["observation_level"],
                row["transaction_date"],
                row["filer_name"],
                row["filer_id"],
                row["transaction_id"],
                row["counterparty"],
                row["subtype"],
                f"{float(row['amount']):,.2f}" if row["amount"] is not None else "",
                f"{float(row['aggregate_amount']):,.2f}"
                if row["aggregate_amount"] is not None
                else "",
                row["filed_date"],
                row["due_date"],
                row["fields_to_review"],
                row["evidence_summary"],
                citation_links_html(rule),
                rule["limitations"],
                finding_id,
                action,
            )
        )
        if len(output) >= options["max_rows"]:
            break
    return output


def _query(form) -> List[Tuple]:
    options = _options(form or {})
    options["excluded"] = all_excluded_ids(META["key"])
    conn = connect_ro()
    conn.row_factory = sqlite3.Row
    try:
        selected = options["rule_id"]
        raw: list[dict] = []
        if selected == "all":
            for rule in active_oregon_law_rules(run_in_all=True):
                raw.extend(RUNNERS[rule["rule_id"]](conn, options))
        else:
            raw.extend(RUNNERS[selected](conn, options))
        return _format(raw, options)
    finally:
        conn.close()


def run(form):
    return HEADERS, _query(form)


def export_headers(form):
    return HEADERS[:-1]


def export_rows(form) -> Iterable[Tuple]:
    rows = []
    for row in _query(form):
        values = list(row[:-1])
        values[18] = citation_text(oregon_law_rule(values[3]))
        rows.append(tuple(values))
    return rows
