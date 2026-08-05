"""Versioned observational rules for filing and amendment review."""

from __future__ import annotations

import sqlite3
from typing import Iterable, List, Tuple

from cfor.common import connect_ro, html_escape, parse_id_list
from cfor.compliance import load_reporting_ruleset, reporting_rule
from cfor.review_store import filter_excluded_rows, review_action_html


RULESET = load_reporting_ruleset()

META = {
    "key": "reporting_review",
    "name": "Reporting & Compliance Review",
    "description": (
        "Apply versioned, observational review rules to recorded filing dates, "
        "bulk filing clusters, transaction-version changes, and penalty statuses. "
        "These are research observations, not legal conclusions."
    ),
    "trusted_html_columns": ["review_action"],
}

HEADERS = [
    "ruleset_version",
    "rule_id",
    "rule_name",
    "observation_level",
    "severity",
    "observation_date",
    "filer_name",
    "filer_id",
    "transaction_ids",
    "original_id",
    "case_number",
    "subtype",
    "amount",
    "days_after_due",
    "evidence_summary",
    "finding_id",
    "review_action",
]
META["headers"] = HEADERS

RULE_OPTIONS = [
    ("all", "All available observational rules"),
    ("recorded_filing_after_due_date", "Recorded filing date after due date"),
    ("bulk_late_filing_cluster", "Bulk late-filing cluster"),
    ("material_transaction_version_change", "Material transaction-version change"),
    ("penalty_status_needs_attention", "Penalty status needing attention"),
]


def _rule_options(selected: str) -> str:
    return "".join(
        f'<option value="{html_escape(value)}"'
        f'{" selected" if value == selected else ""}>'
        f"{html_escape(label)}</option>"
        for value, label in RULE_OPTIONS
    )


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


def render_fields(form) -> str:
    f = form or {}
    return f"""
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap; align-items:end;">
      <label style="flex:1 1 260px;"><b>Filer ID(s)</b><br>
        <input name="filer_ids" value="{html_escape(f.get('filer_ids', ''))}" required placeholder="Required; comma-separated" style="width:100%;">
      </label>
      <label style="flex:1 1 360px;">Observation rule<br>
        <select name="rule_id" style="width:100%;">{_rule_options(f.get('rule_id', 'all'))}</select>
      </label>
      <label>Transaction/final-order start<br><input type="date" name="start_date" value="{html_escape(f.get('start_date', ''))}"></label>
      <label>Transaction/final-order end<br><input type="date" name="end_date" value="{html_escape(f.get('end_date', ''))}"></label>
    </div>
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap; align-items:end;">
      <label>Minimum days after due date<br><input type="number" name="min_delay_days" value="{html_escape(f.get('min_delay_days', '7'))}" min="1" max="5000" style="width:130px;"></label>
      <label>Minimum transactions in filing cluster<br><input type="number" name="min_cluster_count" value="{html_escape(f.get('min_cluster_count', '10'))}" min="2" max="10000" style="width:130px;"></label>
      <label>Minimum amendment amount change<br><input type="number" name="min_amount_change" value="{html_escape(f.get('min_amount_change', '100'))}" min="0" step="0.01" style="width:130px;"></label>
      <label>Maximum findings<br><input type="number" name="max_rows" value="{html_escape(f.get('max_rows', '500'))}" min="1" max="5000" style="width:110px;"></label>
    </div>
    <p class="hint"><b>Ruleset:</b> {html_escape(RULESET['ruleset_id'])} {html_escape(RULESET['version'])}, dated {html_escape(RULESET['effective_as_of'])}.</p>
    <p class="hint">{html_escape(RULESET['disclaimer'])}</p>
    """


def _options(form) -> dict:
    filer_ids = parse_id_list((form or {}).get("filer_ids", ""))
    if not filer_ids:
        raise ValueError("At least one Filer ID is required.")
    rule_id = (form or {}).get("rule_id", "all")
    if rule_id not in {value for value, _ in RULE_OPTIONS}:
        rule_id = "all"
    return {
        "filer_ids": filer_ids,
        "rule_id": rule_id,
        "start_date": ((form or {}).get("start_date") or "").strip(),
        "end_date": ((form or {}).get("end_date") or "").strip(),
        "min_delay_days": _to_int(
            (form or {}).get("min_delay_days"), 7, 1, 5000
        ),
        "min_cluster_count": _to_int(
            (form or {}).get("min_cluster_count"), 10, 2, 10000
        ),
        "min_amount_change": _to_float(
            (form or {}).get("min_amount_change"), 100, 0, 1e9
        ),
        "max_rows": _to_int((form or {}).get("max_rows"), 500, 1, 5000),
    }


def _severity_for_delay(days: int) -> str:
    if days >= 180:
        return "high_attention"
    if days >= 30:
        return "attention"
    return "review"


def _date_conditions(column: str, options: dict, params: list) -> list[str]:
    clauses = []
    if options["start_date"]:
        clauses.append(f"{column} >= ?")
        params.append(options["start_date"])
    if options["end_date"]:
        clauses.append(f"{column} <= ?")
        params.append(options["end_date"])
    return clauses


def _late_filing_rows(conn: sqlite3.Connection, options: dict) -> list[dict]:
    placeholders = ",".join("?" for _ in options["filer_ids"])
    params: list[object] = [*options["filer_ids"], options["min_delay_days"]]
    clauses = [
        f"t.FILER_ID IN ({placeholders})",
        "JULIANDAY(t.filed_date_iso) - JULIANDAY(t.due_date_iso) >= ?",
    ]
    clauses.extend(_date_conditions("t.tran_date_iso", options, params))
    params.append(options["max_rows"] * 3)
    rows = conn.execute(
        f"""
        SELECT
            t.filed_date_iso AS observation_date,
            t.FILER AS filer_name,
            t.FILER_ID AS filer_id,
            t.TRAN_ID AS transaction_ids,
            t.ORIGINAL_ID AS original_id,
            NULL AS case_number,
            t.SUBTYPE AS subtype,
            t.amount_num AS amount,
            CAST(JULIANDAY(t.filed_date_iso) - JULIANDAY(t.due_date_iso) AS INTEGER) AS days_after_due,
            t.tran_date_iso,
            t.due_date_iso,
            t.TRAN_STATUS
        FROM transactions AS t
        WHERE {' AND '.join(clauses)}
        ORDER BY days_after_due DESC, ABS(COALESCE(t.amount_num, 0)) DESC
        LIMIT ?
        """,
        params,
    ).fetchall()
    output = []
    for row in rows:
        value = dict(row)
        value.update(
            {
                "rule_id": "recorded_filing_after_due_date",
                "severity": _severity_for_delay(int(row["days_after_due"])),
                "evidence_summary": (
                    f"Transaction {row['transaction_ids']} is dated {row['tran_date_iso']}, "
                    f"has recorded due date {row['due_date_iso']}, and recorded filing date "
                    f"{str(row['observation_date'])[:10]} ({int(row['days_after_due'])} days later; "
                    f"status {row['TRAN_STATUS'] or 'not stated'})."
                ),
            }
        )
        output.append(value)
    return output


def _bulk_cluster_rows(conn: sqlite3.Connection, options: dict) -> list[dict]:
    placeholders = ",".join("?" for _ in options["filer_ids"])
    params: list[object] = [*options["filer_ids"], options["min_delay_days"]]
    clauses = [
        f"t.FILER_ID IN ({placeholders})",
        "JULIANDAY(t.filed_date_iso) - JULIANDAY(t.due_date_iso) >= ?",
    ]
    clauses.extend(_date_conditions("t.tran_date_iso", options, params))
    params.extend([options["min_cluster_count"], options["max_rows"] * 3])
    rows = conn.execute(
        f"""
        SELECT
            DATE(t.filed_date_iso) AS observation_date,
            MAX(t.FILER) AS filer_name,
            t.FILER_ID AS filer_id,
            GROUP_CONCAT(DISTINCT t.TRAN_ID) AS transaction_ids,
            NULL AS original_id,
            NULL AS case_number,
            NULL AS subtype,
            SUM(COALESCE(t.amount_num, 0)) AS amount,
            CAST(AVG(JULIANDAY(t.filed_date_iso) - JULIANDAY(t.due_date_iso)) AS INTEGER) AS days_after_due,
            COUNT(*) AS cluster_count,
            MIN(t.tran_date_iso) AS first_transaction_date,
            MAX(t.tran_date_iso) AS last_transaction_date,
            MAX(CAST(JULIANDAY(t.filed_date_iso) - JULIANDAY(t.due_date_iso) AS INTEGER)) AS max_days_after_due
        FROM transactions AS t
        WHERE {' AND '.join(clauses)}
        GROUP BY t.FILER_ID, DATE(t.filed_date_iso)
        HAVING COUNT(*) >= ?
        ORDER BY cluster_count DESC, max_days_after_due DESC
        LIMIT ?
        """,
        params,
    ).fetchall()
    output = []
    for row in rows:
        value = dict(row)
        value.update(
            {
                "rule_id": "bulk_late_filing_cluster",
                "severity": "high_attention" if row["cluster_count"] >= 100 else "attention",
                "evidence_summary": (
                    f"{int(row['cluster_count'])} transactions dated {row['first_transaction_date']} "
                    f"through {row['last_transaction_date']} share recorded filing date "
                    f"{row['observation_date']}; average recorded delay is "
                    f"{int(row['days_after_due'])} days and maximum is "
                    f"{int(row['max_days_after_due'])} days."
                ),
            }
        )
        output.append(value)
    return output


def _amendment_rows(conn: sqlite3.Connection, options: dict) -> list[dict]:
    placeholders = ",".join("?" for _ in options["filer_ids"])
    params: list[object] = [*options["filer_ids"]]
    version_filters = [f"FILER_ID IN ({placeholders})"]
    version_filters.extend(_date_conditions("tran_date_iso", options, params))
    params.extend([options["min_amount_change"], options["max_rows"] * 3])
    rows = conn.execute(
        f"""
        WITH versions AS (
            SELECT
                t.*,
                LAG(t.TRAN_ID) OVER version_order AS prior_transaction_id,
                LAG(t.amount_num) OVER version_order AS prior_amount,
                LAG(t.contributor_payee_norm) OVER version_order AS prior_counterparty_norm,
                LAG(t.CONTRIBUTOR_PAYEE) OVER version_order AS prior_counterparty,
                LAG(t.SUBTYPE) OVER version_order AS prior_subtype,
                LAG(t.tran_date_iso) OVER version_order AS prior_transaction_date
            FROM transactions AS t
            WHERE NULLIF(TRIM(t.ORIGINAL_ID), '') IS NOT NULL
              AND {' AND '.join(version_filters)}
            WINDOW version_order AS (
                PARTITION BY t.ORIGINAL_ID
                ORDER BY CAST(t.TRAN_ID AS INTEGER), t.source_line_number
            )
        )
        SELECT
            filed_date_iso AS observation_date,
            FILER AS filer_name,
            FILER_ID AS filer_id,
            prior_transaction_id || ', ' || TRAN_ID AS transaction_ids,
            ORIGINAL_ID AS original_id,
            NULL AS case_number,
            SUBTYPE AS subtype,
            amount_num AS amount,
            NULL AS days_after_due,
            prior_amount,
            prior_counterparty,
            CONTRIBUTOR_PAYEE AS current_counterparty,
            prior_subtype,
            prior_transaction_date,
            tran_date_iso,
            ABS(COALESCE(amount_num, 0) - COALESCE(prior_amount, 0)) AS amount_change
        FROM versions
        WHERE prior_transaction_id IS NOT NULL
          AND (
              ABS(COALESCE(amount_num, 0) - COALESCE(prior_amount, 0)) >= ?
              OR COALESCE(contributor_payee_norm, '') <> COALESCE(prior_counterparty_norm, '')
              OR COALESCE(SUBTYPE, '') <> COALESCE(prior_subtype, '')
              OR COALESCE(tran_date_iso, '') <> COALESCE(prior_transaction_date, '')
          )
        ORDER BY amount_change DESC, observation_date DESC
        LIMIT ?
        """,
        params,
    ).fetchall()
    output = []
    for row in rows:
        changes = []
        if float(row["amount_change"] or 0) >= options["min_amount_change"]:
            changes.append(
                f"amount ${float(row['prior_amount'] or 0):,.2f} to ${float(row['amount'] or 0):,.2f}"
            )
        if (row["prior_counterparty"] or "") != (row["current_counterparty"] or ""):
            changes.append(
                f"counterparty {row['prior_counterparty'] or '(blank)'} to {row['current_counterparty'] or '(blank)'}"
            )
        if (row["prior_subtype"] or "") != (row["subtype"] or ""):
            changes.append(
                f"subtype {row['prior_subtype'] or '(blank)'} to {row['subtype'] or '(blank)'}"
            )
        if (row["prior_transaction_date"] or "") != (row["tran_date_iso"] or ""):
            changes.append(
                f"transaction date {row['prior_transaction_date']} to {row['tran_date_iso']}"
            )
        value = dict(row)
        value.update(
            {
                "rule_id": "material_transaction_version_change",
                "severity": "attention" if float(row["amount_change"] or 0) >= 1000 else "review",
                "evidence_summary": (
                    f"ORIGINAL_ID {row['original_id']} changed: " + "; ".join(changes)
                ),
            }
        )
        output.append(value)
    return output


def _penalty_rows(conn: sqlite3.Connection, options: dict) -> list[dict]:
    placeholders = ",".join("?" for _ in options["filer_ids"])
    params: list[object] = [*options["filer_ids"]]
    clauses = [
        f"p.filer_id IN ({placeholders})",
        "p.status IN ('Final Order Issued - Penalty Assessed', 'Referred to Collections')",
    ]
    clauses.extend(_date_conditions("p.final_order_date", options, params))
    params.append(options["max_rows"] * 3)
    try:
        rows = conn.execute(
            f"""
            SELECT
                p.final_order_date AS observation_date,
                p.filer_name,
                p.filer_id,
                NULL AS transaction_ids,
                NULL AS original_id,
                p.case_number,
                NULL AS subtype,
                p.penalty_amount AS amount,
                NULL AS days_after_due,
                p.status,
                p.violation,
                p.violation_month,
                p.violation_year
            FROM campaign_finance_penalties AS p
            WHERE {' AND '.join(clauses)}
            ORDER BY p.final_order_date DESC, p.penalty_amount DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
    except sqlite3.Error:
        return []
    output = []
    for row in rows:
        value = dict(row)
        value.update(
            {
                "rule_id": "penalty_status_needs_attention",
                "severity": "high_attention" if row["status"] == "Referred to Collections" else "attention",
                "evidence_summary": (
                    f"Oregon penalty case {row['case_number']} lists {row['violation']} "
                    f"for {row['violation_month']} {row['violation_year']}, "
                    f"${float(row['amount'] or 0):,.2f}, status {row['status']}."
                ),
            }
        )
        output.append(value)
    return output


def _format(raw_rows: list[dict], options: dict) -> List[Tuple]:
    output = []
    for row in raw_rows:
        rule = reporting_rule(row["rule_id"])
        transaction_ids = row.get("transaction_ids") or ""
        first_date = str(row.get("observation_date") or "")[:10]
        interest_score = {
            "high_attention": 85,
            "attention": 70,
            "review": 50,
        }.get(row["severity"], 40)
        payload = {
            "pattern_type": rule["name"],
            "first_date": first_date,
            "last_date": first_date,
            "committee_ids": str(row.get("filer_id") or ""),
            "transaction_ids": transaction_ids,
            "explanation": row["evidence_summary"],
            "interest_score": interest_score,
            "rule_id": row["rule_id"],
            "severity": row["severity"],
            "case_number": str(row.get("case_number") or ""),
        }
        finding_id, action = review_action_html(META["key"], payload)
        output.append(
            (
                RULESET["version"],
                row["rule_id"],
                rule["name"],
                rule["observation_level"],
                row["severity"],
                first_date,
                row.get("filer_name") or "",
                row.get("filer_id") or "",
                transaction_ids,
                row.get("original_id") or "",
                row.get("case_number") or "",
                row.get("subtype") or "",
                f"{float(row['amount']):,.2f}" if row.get("amount") is not None else "",
                row.get("days_after_due") if row.get("days_after_due") is not None else "",
                row["evidence_summary"],
                finding_id,
                action,
            )
        )
    severity_order = {"high_attention": 0, "attention": 1, "review": 2}
    output.sort(key=lambda value: (severity_order.get(value[4], 9), value[5], value[1]))
    return output[: options["max_rows"]]


def _query(form) -> List[Tuple]:
    options = _options(form or {})
    conn = connect_ro()
    conn.row_factory = sqlite3.Row
    try:
        selected = options["rule_id"]
        raw: list[dict] = []
        if selected in {"all", "recorded_filing_after_due_date"}:
            raw.extend(_late_filing_rows(conn, options))
        if selected in {"all", "bulk_late_filing_cluster"}:
            raw.extend(_bulk_cluster_rows(conn, options))
        if selected in {"all", "material_transaction_version_change"}:
            raw.extend(_amendment_rows(conn, options))
        if selected in {"all", "penalty_status_needs_attention"}:
            raw.extend(_penalty_rows(conn, options))
        return filter_excluded_rows(_format(raw, options))
    finally:
        conn.close()


def run(form):
    return HEADERS, _query(form)


def export_headers(form):
    return HEADERS[:-1]


def export_rows(form) -> Iterable[Tuple]:
    return [row[:-1] for row in _query(form)]
