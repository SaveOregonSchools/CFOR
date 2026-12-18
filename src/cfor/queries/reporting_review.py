"""Versioned observational rules for filing and amendment review."""

from __future__ import annotations

import sqlite3
from typing import Iterable, List, Tuple

from cfor.common import connect_ro, html_escape, parse_id_list
from cfor.compliance import load_reporting_ruleset, reporting_rule
from cfor.queries._filing_history import current_cte, filing_cte, original_join, timing_description
from cfor.review_store import all_excluded_ids, review_action_html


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
    ("amended_committee_or_purpose", "Revised committee ID or purpose code"),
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
    <p class="hint">Timing uses dates from the same original filing when available.
      The individual timing rule also lists unverified amendments for context.
      Clusters use verified originals. Version changes compare each current amendment
      with its complete original, using the current transaction date for filtering.
      Revised ID or purpose compares the current amendment to its linked complete
      predecessor. Both values must be present.</p>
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
    cte, params = filing_cte(conn, options)
    rows = conn.execute(
        cte + """
        SELECT report_filed AS observation_date, FILER AS filer_name,
               FILER_ID AS filer_id, evidence_ids AS transaction_ids,
               ORIGINAL_ID AS original_id, SUBTYPE AS subtype, amount_num AS amount,
               CAST(delay_days AS INTEGER) AS days_after_due,
               tran_date_iso, report_due, TRAN_STATUS, TRAN_ID,
               original_known, prior_id, prior_date
        FROM timing
        WHERE delay_days >= ? AND (original_known OR ?)
        ORDER BY original_known DESC, delay_days DESC, ABS(amount_num) DESC, TRAN_ID
        LIMIT ?
        """,
        [*params, options["min_delay_days"], options["rule_id"] != "all",
         options["max_rows"] * 3 + len(options.get("excluded", ()))],
    ).fetchall()
    output = []
    for row in rows:
        days = int(row["days_after_due"])
        output.append({
            **dict(row),
            "rule_id": "recorded_filing_after_due_date",
            "severity": _severity_for_delay(days) if row["original_known"] else "review",
            "evidence_summary": (
                f"{timing_description(row)} Recorded due date {row['report_due']}, "
                f"filing date {row['observation_date']} ({days} full days later)."
            ),
        })
    return output


def _bulk_cluster_rows(conn: sqlite3.Connection, options: dict) -> list[dict]:
    cte, params = filing_cte(conn, options)
    rows = conn.execute(
        cte + """
        SELECT DATE(report_filed) AS observation_date,
               MAX(FILER) AS filer_name, FILER_ID AS filer_id,
               GROUP_CONCAT(evidence_ids) AS transaction_ids,
               SUM(amount_num) AS amount,
               CAST(AVG(delay_days) AS INTEGER) AS days_after_due,
               COUNT(*) AS cluster_count,
               MIN(COALESCE(prior_date, tran_date_iso)) AS first_transaction_date,
               MAX(COALESCE(prior_date, tran_date_iso)) AS last_transaction_date,
               CAST(MAX(delay_days) AS INTEGER) AS max_days_after_due
        FROM timing
        WHERE original_known AND delay_days >= ?
        GROUP BY FILER_ID, DATE(report_filed)
        HAVING COUNT(*) >= ?
        ORDER BY cluster_count DESC, max_days_after_due DESC, observation_date DESC, FILER_ID
        LIMIT ?
        """,
        [*params, options["min_delay_days"], options["min_cluster_count"],
         options["max_rows"] * 3 + len(options.get("excluded", ()))],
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
                    f"through {row['last_transaction_date']} share recorded original filing date "
                    f"{row['observation_date']}; average recorded delay is "
                    f"{int(row['days_after_due'])} days and maximum is "
                    f"{int(row['max_days_after_due'])} days."
                ),
            }
        )
        output.append(value)
    return output


def _amendment_rows(conn: sqlite3.Connection, options: dict) -> list[dict]:
    cte, params = current_cte(conn, options)
    rows = conn.execute(
        cte + f"""
        SELECT t.filed_date_iso AS observation_date, t.FILER AS filer_name,
               t.FILER_ID AS filer_id, p.TRAN_ID || ', ' || t.TRAN_ID AS transaction_ids,
               t.ORIGINAL_ID AS original_id, t.SUBTYPE AS subtype, t.amount_num AS amount,
               p.amount_num AS prior_amount, p.CONTRIBUTOR_PAYEE AS prior_counterparty,
               t.CONTRIBUTOR_PAYEE AS current_counterparty,
               p.SUBTYPE AS prior_subtype, p.tran_date_iso AS prior_transaction_date,
               t.tran_date_iso, ABS(t.amount_num - p.amount_num) AS amount_change,
               COALESCE(t.contributor_payee_norm, '') <> COALESCE(p.contributor_payee_norm, '')
                   AS changed_party
        FROM current_rows t
        {original_join(conn)}
        WHERE t.TRAN_STATUS = 'Amended' AND p.TRAN_ID IS NOT NULL
          AND ((amount_change > 0 AND amount_change >= ?) OR changed_party
               OR COALESCE(t.SUBTYPE, '') <> COALESCE(p.SUBTYPE, '')
               OR COALESCE(t.tran_date_iso, '') <> COALESCE(p.tran_date_iso, ''))
        ORDER BY amount_change DESC, observation_date DESC, t.TRAN_ID
        LIMIT ?
        """,
        [*params, options["min_amount_change"], options["max_rows"] * 3 + len(options.get("excluded", ()))],
    ).fetchall()
    output = []
    for row in rows:
        changes = []
        if row["amount_change"] and row["amount_change"] >= options["min_amount_change"]:
            changes.append(
                f"amount ${float(row['prior_amount'] or 0):,.2f} to ${float(row['amount'] or 0):,.2f}"
            )
        if row["changed_party"]:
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
                    f"Original to current amendment ({row['transaction_ids']}): " + "; ".join(changes)
                ),
            }
        )
        output.append(value)
    return output


def _revision_rows(conn: sqlite3.Connection, options: dict) -> list[dict]:
    fields = {r[1].lower() for r in conn.execute("PRAGMA table_info(transactions_all)")}
    if not {"contributor_payee_committee_id", "source_transaction_history_id",
            "purpose_codes", "is_complete", "is_deleted"} <= fields:
        if options["rule_id"] == "amended_committee_or_purpose":
            raise ValueError("This check needs a full transaction history with predecessor IDs and purpose codes.")
        return []
    cte, params = current_cte(conn, options)
    # Empty or unknown values cannot demonstrate a reassignment. The explicit
    # link also catches revisions after the original was already amended.
    rows = conn.execute(cte + """
        SELECT t.filed_date_iso AS observation_date, t.FILER AS filer_name, t.FILER_ID AS filer_id,
               p.TRAN_ID || ', ' || t.TRAN_ID AS transaction_ids, t.ORIGINAL_ID AS original_id,
               t.SUBTYPE AS subtype, t.amount_num AS amount,
               NULLIF(TRIM(p.CONTRIBUTOR_PAYEE_COMMITTEE_ID),'') AS old_party,
               NULLIF(TRIM(t.CONTRIBUTOR_PAYEE_COMMITTEE_ID),'') AS new_party,
               NULLIF(TRIM(p.PURPOSE_CODES),'') AS old_purpose,
               NULLIF(TRIM(t.PURPOSE_CODES),'') AS new_purpose
        FROM current_rows t JOIN transactions_all p
          ON p.TRAN_ID=t.source_transaction_history_id AND p.FILER_ID=t.FILER_ID
         AND p.ORIGINAL_ID=t.ORIGINAL_ID AND p.TRAN_ID<>t.TRAN_ID
         AND p.is_complete=1 AND p.is_deleted=0
        WHERE t.TRAN_STATUS='Amended'
          AND (old_party <> new_party OR LOWER(old_purpose) <> LOWER(new_purpose))
        ORDER BY (old_party <> new_party) IS TRUE DESC, ABS(t.amount_num) DESC, t.TRAN_ID
        LIMIT ?
    """, [*params, options["max_rows"] * 3 + len(options.get("excluded", ()))])
    output = []
    for row in rows:
        changes = []
        if row["old_party"] and row["new_party"] and row["old_party"] != row["new_party"]:
            changes.append(f"committee ID {row['old_party']} to {row['new_party']}")
        if (row["old_purpose"] and row["new_purpose"]
                and row["old_purpose"].casefold() != row["new_purpose"].casefold()):
            changes.append(f"purpose code {row['old_purpose']} to {row['new_purpose']}")
        if changes:
            output.append(dict(row, rule_id="amended_committee_or_purpose",
                               severity="attention" if changes[0].startswith("committee") else "review",
                               evidence_summary=(
                                   f"Predecessor to current amendment ({row['transaction_ids']}) changed "
                                   + " and ".join(changes)
                                   + ". A coding correction could explain the change. Verify the source filings."
                               )))
    return output


def _penalty_rows(conn: sqlite3.Connection, options: dict) -> list[dict]:
    placeholders = ",".join("?" for _ in options["filer_ids"])
    params: list[object] = [*options["filer_ids"]]
    clauses = [
        f"p.filer_id IN ({placeholders})",
        "p.status IN ('Final Order Issued - Penalty Assessed', 'Referred to Collections')",
    ]
    clauses.extend(_date_conditions("p.final_order_date", options, params))
    params.append(options["max_rows"] * 3 + len(options.get("excluded", ())))
    if not conn.execute("PRAGMA table_info(campaign_finance_penalties)").fetchone():
        if options["rule_id"] == "penalty_status_needs_attention":
            raise ValueError("The penalty records are unavailable in this database.")
        return []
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
    severity_order = {"high_attention": 0, "attention": 1, "review": 2}
    raw_rows.sort(key=lambda row: severity_order.get(row["severity"], 9))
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
            "ruleset_version": RULESET["version"],
            "review_method": "original-filing-v2",
            "severity": row["severity"],
            "case_number": str(row.get("case_number") or ""),
        }
        finding_id, action = review_action_html(META["key"], payload)
        if finding_id in options.get("excluded", ()):
            continue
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
        if selected in {"all", "recorded_filing_after_due_date"}:
            raw.extend(_late_filing_rows(conn, options))
        if selected in {"all", "bulk_late_filing_cluster"}:
            raw.extend(_bulk_cluster_rows(conn, options))
        if selected in {"all", "material_transaction_version_change"}:
            changes = _amendment_rows(conn, options)
            raw.extend(changes)
        if selected in {"all", "amended_committee_or_purpose"}:
            by_pair = {r["transaction_ids"]: r for r in changes} if selected == "all" else {}
            for revision in _revision_rows(conn, options):
                existing = by_pair.get(revision["transaction_ids"])
                if existing:
                    existing["evidence_summary"] += " " + revision["evidence_summary"]
                    if revision["severity"] == "attention":
                        existing["severity"] = "attention"
                else:
                    raw.append(revision)
        if selected in {"all", "penalty_status_needs_attention"}:
            raw.extend(_penalty_rows(conn, options))
        return _format(raw, options)
    finally:
        conn.close()


def run(form):
    return HEADERS, _query(form)


def export_headers(form):
    return HEADERS[:-1]


def export_rows(form) -> Iterable[Tuple]:
    return [row[:-1] for row in _query(form)]
