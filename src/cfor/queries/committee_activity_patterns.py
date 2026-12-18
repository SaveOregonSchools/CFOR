"""Explainable burst and behavior-shift detectors for committee transfers."""

from __future__ import annotations

import math
import sqlite3
from collections import defaultdict
from datetime import date
from statistics import mean
from typing import Iterable, List, Tuple

from cfor.common import connect_ro, html_escape, parse_id_list
from cfor.review_store import filter_excluded_rows, review_action_html


META = {
    "key": "committee_activity_patterns",
    "name": "Committee Activity Patterns",
    "description": (
        "Find rapid hub/spoke dispersal, repeated-amount bursts, and annual "
        "activity shifts in committee-to-committee transfers. Results are leads "
        "for review, not findings of wrongdoing."
    ),
    "trusted_html_columns": ["review_action"],
}

HEADERS = [
    "interest_score",
    "pattern_type",
    "first_date",
    "last_date",
    "focus_committee",
    "direction",
    "transaction_count",
    "distinct_counterparties",
    "total_amount",
    "common_amount",
    "comparison_period",
    "change_ratio",
    "shared_filing_person",
    "penalty_context",
    "transaction_ids",
    "explanation",
    "finding_id",
    "review_action",
]
META["headers"] = HEADERS

PATTERNS = [
    ("all", "All available activity patterns"),
    ("outbound_burst", "Rapid outbound hub/spoke dispersal"),
    ("repeated_amount", "Repeated-amount burst to multiple committees"),
    ("annual_shift", "Year-over-year transfer activity shift"),
]


def _select_options(selected: str) -> str:
    return "".join(
        f'<option value="{html_escape(value)}"'
        f'{" selected" if value == selected else ""}>'
        f"{html_escape(label)}</option>"
        for value, label in PATTERNS
    )


def _to_int(value, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value or default)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, min(parsed, maximum))


def _to_float(value, default: float, minimum: float, maximum: float) -> float:
    try:
        parsed = float(value or default)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, min(parsed, maximum))


def render_fields(form) -> str:
    f = form or {}
    return f"""
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap; align-items:end;">
      <label style="flex:1 1 190px;"><b>Committee ID</b><br>
        <input name="committee_id" value="{html_escape(f.get('committee_id', ''))}" required inputmode="numeric" placeholder="Required" style="width:100%;">
      </label>
      <label style="flex:1 1 320px;">Pattern<br>
        <select name="pattern_type" style="width:100%;">{_select_options(f.get('pattern_type', 'all'))}</select>
      </label>
      <label>Start date<br><input type="date" name="start_date" value="{html_escape(f.get('start_date', ''))}"></label>
      <label>End date<br><input type="date" name="end_date" value="{html_escape(f.get('end_date', ''))}"></label>
    </div>

    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap; align-items:end;">
      <label>Minimum transfer<br><input type="number" name="min_amount" value="{html_escape(f.get('min_amount', '500'))}" min="0" step="0.01" style="width:130px;"></label>
      <label>Burst window days<br><input type="number" name="window_days" value="{html_escape(f.get('window_days', '7'))}" min="0" max="90" style="width:120px;"></label>
      <label>Minimum counterparties<br><input type="number" name="min_counterparties" value="{html_escape(f.get('min_counterparties', '3'))}" min="2" max="100" style="width:130px;"></label>
      <label>Annual change multiple<br><input type="number" name="change_multiple" value="{html_escape(f.get('change_multiple', '2.5'))}" min="1.1" max="100" step="0.1" style="width:130px;"></label>
      <label>Maximum findings<br><input type="number" name="max_rows" value="{html_escape(f.get('max_rows', '250'))}" min="1" max="2000" style="width:110px;"></label>
    </div>

    <p class="hint">
      Burst windows are rolling, not calendar-week buckets. Annual shifts compare
      a year with the mean of up to three earlier years. Penalty notices are shown
      only as context and do not increase the interest score.
    </p>
    """


def _options(form) -> dict:
    ids = parse_id_list((form or {}).get("committee_id", ""))
    if not ids:
        raise ValueError("A Committee ID is required.")
    pattern_type = (form or {}).get("pattern_type", "all")
    if pattern_type not in {value for value, _ in PATTERNS}:
        pattern_type = "all"
    return {
        "committee_id": ids[0],
        "pattern_type": pattern_type,
        "start_date": ((form or {}).get("start_date") or "").strip(),
        "end_date": ((form or {}).get("end_date") or "").strip(),
        "min_amount": _to_float((form or {}).get("min_amount"), 500, 0, 1e9),
        "window_days": _to_int((form or {}).get("window_days"), 7, 0, 90),
        "min_counterparties": _to_int(
            (form or {}).get("min_counterparties"), 3, 2, 100
        ),
        "change_multiple": _to_float(
            (form or {}).get("change_multiple"), 2.5, 1.1, 100
        ),
        "max_rows": _to_int((form or {}).get("max_rows"), 250, 1, 2000),
    }


def _ensure_schema(conn: sqlite3.Connection) -> None:
    names = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
        )
    }
    if not {"v_committee_money_edges", "committee_filing_people"}.issubset(names):
        raise RuntimeError(
            "Investigation data is not available. Run "
            ".venv\\Scripts\\python scripts\\build_investigation_data.py first."
        )


def _date_filter(alias: str, options: dict, clauses: list[str], params: list) -> None:
    if options["start_date"]:
        clauses.append(f"{alias}.transaction_date >= ?")
        params.append(options["start_date"])
    if options["end_date"]:
        clauses.append(f"{alias}.transaction_date <= ?")
        params.append(options["end_date"])


def _deduplicate_windows(rows: list[sqlite3.Row]) -> list[dict]:
    seen: set[tuple[str, ...]] = set()
    output = []
    for row in rows:
        transaction_ids = tuple(
            sorted({value for value in (row["transaction_ids"] or "").split(",") if value})
        )
        if not transaction_ids or transaction_ids in seen:
            continue
        seen.add(transaction_ids)
        output.append({**dict(row), "transaction_ids": ", ".join(transaction_ids)})
    return output


def _outbound_bursts(conn: sqlite3.Connection, options: dict) -> list[dict]:
    params: list[object] = [options["committee_id"], options["min_amount"]]
    start_clauses = ["source_committee_id = ?", "amount >= ?"]
    _date_filter("v_committee_money_edges", options, start_clauses, params)
    edge_clauses = []
    edge_params: list[object] = []
    _date_filter("e", options, edge_clauses, edge_params)
    edge_sql = "\n         AND " + "\n         AND ".join(edge_clauses) if edge_clauses else ""
    params.extend([
        options["committee_id"],
        options["min_amount"],
        options["window_days"],
        *edge_params,
        options["min_counterparties"],
        options["max_rows"] * 5,
    ])
    rows = conn.execute(
        f"""
        WITH starts AS (
            SELECT DISTINCT transaction_date AS start_date
            FROM v_committee_money_edges
            WHERE {' AND '.join(start_clauses)}
        )
        SELECT
            'Rapid outbound hub/spoke dispersal' AS pattern_type,
            MIN(e.transaction_date) AS first_date,
            MAX(e.transaction_date) AS last_date,
            COUNT(*) AS transaction_count,
            COUNT(DISTINCT e.target_committee_id) AS distinct_counterparties,
            SUM(e.amount) AS total_amount,
            NULL AS common_amount,
            GROUP_CONCAT(DISTINCT e.target_committee_id) AS counterparty_ids,
            GROUP_CONCAT(DISTINCT e.transaction_id) AS transaction_ids
        FROM starts AS s
        JOIN v_committee_money_edges AS e
          ON e.source_committee_id = ?
         AND e.amount >= ?
         AND e.transaction_date BETWEEN s.start_date
                                    AND DATE(s.start_date, '+' || ? || ' days')
         {edge_sql}
        GROUP BY s.start_date
        HAVING COUNT(DISTINCT e.target_committee_id) >= ?
        ORDER BY total_amount DESC, first_date
        LIMIT ?
        """,
        params,
    ).fetchall()
    return _deduplicate_windows(rows)


def _repeated_amount_bursts(
    conn: sqlite3.Connection, options: dict
) -> list[dict]:
    params: list[object] = [options["committee_id"], options["min_amount"]]
    start_clauses = ["source_committee_id = ?", "amount >= ?"]
    _date_filter("v_committee_money_edges", options, start_clauses, params)
    edge_clauses = []
    edge_params: list[object] = []
    _date_filter("e", options, edge_clauses, edge_params)
    edge_sql = "\n         AND " + "\n         AND ".join(edge_clauses) if edge_clauses else ""
    params.extend([
        options["committee_id"],
        options["min_amount"],
        options["window_days"],
        *edge_params,
        options["min_counterparties"],
        options["max_rows"] * 5,
    ])
    rows = conn.execute(
        f"""
        WITH starts AS (
            SELECT DISTINCT transaction_date AS start_date, ROUND(amount, 2) AS amount
            FROM v_committee_money_edges
            WHERE {' AND '.join(start_clauses)}
        )
        SELECT
            'Repeated-amount outbound burst' AS pattern_type,
            MIN(e.transaction_date) AS first_date,
            MAX(e.transaction_date) AS last_date,
            COUNT(*) AS transaction_count,
            COUNT(DISTINCT e.target_committee_id) AS distinct_counterparties,
            SUM(e.amount) AS total_amount,
            s.amount AS common_amount,
            GROUP_CONCAT(DISTINCT e.target_committee_id) AS counterparty_ids,
            GROUP_CONCAT(DISTINCT e.transaction_id) AS transaction_ids
        FROM starts AS s
        JOIN v_committee_money_edges AS e
          ON e.source_committee_id = ?
         AND e.amount >= ?
         AND ROUND(e.amount, 2) = s.amount
         AND e.transaction_date BETWEEN s.start_date
                                    AND DATE(s.start_date, '+' || ? || ' days')
         {edge_sql}
        GROUP BY s.start_date, s.amount
        HAVING COUNT(DISTINCT e.target_committee_id) >= ?
        ORDER BY total_amount DESC, first_date
        LIMIT ?
        """,
        params,
    ).fetchall()
    return _deduplicate_windows(rows)


def _annual_shifts(conn: sqlite3.Connection, options: dict) -> list[dict]:
    params: list[object] = [options["committee_id"], options["min_amount"]]
    clauses = ["committee_id = ?", "amount >= ?"]
    if options["start_date"]:
        clauses.append("transaction_date >= ?")
        params.append(options["start_date"])
    if options["end_date"]:
        clauses.append("transaction_date <= ?")
        params.append(options["end_date"])
    rows = conn.execute(
        f"""
        WITH activity AS (
            SELECT
                source_committee_id AS committee_id,
                transaction_date,
                amount,
                target_committee_id AS counterparty_id,
                transaction_id,
                'outbound' AS direction
            FROM v_committee_money_edges
            WHERE source_committee_id = ? AND amount >= ?

            UNION ALL

            SELECT
                target_committee_id,
                transaction_date,
                amount,
                source_committee_id,
                transaction_id,
                'inbound'
            FROM v_committee_money_edges
            WHERE target_committee_id = ? AND amount >= ?
        )
        SELECT
            CAST(STRFTIME('%Y', transaction_date) AS INTEGER) AS activity_year,
            direction,
            COUNT(*) AS transaction_count,
            COUNT(DISTINCT counterparty_id) AS distinct_counterparties,
            SUM(amount) AS total_amount,
            MIN(transaction_date) AS first_date,
            MAX(transaction_date) AS last_date,
            GROUP_CONCAT(DISTINCT counterparty_id) AS counterparty_ids,
            GROUP_CONCAT(DISTINCT transaction_id) AS transaction_ids
        FROM activity
        WHERE {' AND '.join(clauses)}
        GROUP BY activity_year, direction
        ORDER BY direction, activity_year
        """,
        [
            options["committee_id"],
            options["min_amount"],
            options["committee_id"],
            options["min_amount"],
            *params,
        ],
    ).fetchall()

    by_direction: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for row in rows:
        by_direction[row["direction"]].append(row)

    findings = []
    for direction, annual in by_direction.items():
        for index, current in enumerate(annual):
            prior = annual[max(0, index - 3):index]
            if not prior:
                continue
            prior_total = mean(float(row["total_amount"] or 0) for row in prior)
            prior_count = mean(int(row["transaction_count"] or 0) for row in prior)
            prior_counterparties = mean(
                int(row["distinct_counterparties"] or 0) for row in prior
            )
            current_values = {
                "amount": float(current["total_amount"] or 0),
                "transactions": int(current["transaction_count"] or 0),
                "counterparties": int(current["distinct_counterparties"] or 0),
            }
            prior_values = {
                "amount": prior_total,
                "transactions": prior_count,
                "counterparties": prior_counterparties,
            }
            changes = {}
            for metric_name in current_values:
                current_value = current_values[metric_name]
                prior_value = prior_values[metric_name]
                if current_value <= 0 or prior_value <= 0:
                    continue
                raw_ratio = current_value / prior_value
                changes[metric_name] = (
                    max(raw_ratio, 1 / raw_ratio),
                    "increase" if raw_ratio >= 1 else "decrease",
                )
            if not changes:
                continue
            metric, (ratio, change_direction) = max(
                changes.items(), key=lambda item: item[1][0]
            )
            if ratio < options["change_multiple"]:
                continue
            transaction_ids = sorted(
                {
                    value
                    for value in (current["transaction_ids"] or "").split(",")
                    if value
                }
            )
            findings.append(
                {
                    "pattern_type": "Annual committee-transfer activity shift",
                    "first_date": current["first_date"],
                    "last_date": current["last_date"],
                    "transaction_count": current["transaction_count"],
                    "distinct_counterparties": current["distinct_counterparties"],
                    "total_amount": current["total_amount"],
                    "common_amount": None,
                    "counterparty_ids": current["counterparty_ids"],
                    "transaction_ids": ", ".join(transaction_ids[:100]),
                    "direction": direction,
                    "comparison_period": (
                        f"{prior[0]['activity_year']}-{prior[-1]['activity_year']} "
                        f"mean; largest change in {metric} ({change_direction})"
                    ),
                    "change_ratio": ratio,
                    "change_direction": change_direction,
                }
            )
    return findings


def _committee_name(conn: sqlite3.Connection, committee_id: str) -> str:
    row = conn.execute(
        "SELECT filer FROM filers WHERE filer_id = ?", (committee_id,)
    ).fetchone()
    return f"{row[0] if row and row[0] else 'Unknown committee'} ({committee_id})"


def _shared_people(
    conn: sqlite3.Connection,
    committee_ids: list[str],
    first_date: str,
    last_date: str,
) -> str:
    ids = sorted(set(committee_ids))[:200]
    if len(ids) < 2:
        return ""
    placeholders = ",".join("?" for _ in ids)
    rows = conn.execute(
        f"""
        SELECT MAX(person_name), COUNT(DISTINCT committee_id)
        FROM committee_filing_people
        WHERE relationship_type IN ('attester', 'statement_role')
          AND committee_id IN ({placeholders})
          AND first_transaction_date <= ?
          AND last_transaction_date >= ?
        GROUP BY person_name_norm
        HAVING COUNT(DISTINCT committee_id) > 1
        ORDER BY COUNT(DISTINCT committee_id) DESC, MAX(person_name)
        LIMIT 10
        """,
        [*ids, last_date, first_date],
    ).fetchall()
    return "; ".join(row[0] for row in rows if row[0])


def _penalty_context(conn: sqlite3.Connection, committee_id: str) -> str:
    try:
        row = conn.execute(
            """
            SELECT COUNT(*), SUM(penalty_amount)
            FROM campaign_finance_penalties
            WHERE filer_id = ?
            """,
            (committee_id,),
        ).fetchone()
    except sqlite3.Error:
        return ""
    if not row or not row[0]:
        return ""
    return f"{int(row[0])} notice(s), ${float(row[1] or 0):,.2f} assessed"


def _score(finding: dict, window_days: int) -> int:
    if finding["pattern_type"] == "Annual committee-transfer activity shift":
        ratio = float(finding.get("change_ratio") or 0)
        return min(100, round(35 + min(45, max(0, ratio - 1) * 15)))
    counterparty_points = min(30, int(finding["distinct_counterparties"]) * 5)
    amount_points = min(20, math.log10(float(finding["total_amount"] or 0) + 1) * 4)
    elapsed = max(
        0,
        (date.fromisoformat(finding["last_date"]) - date.fromisoformat(finding["first_date"])).days,
    )
    timing_points = 15 if window_days == 0 else 15 * max(0, 1 - elapsed / max(1, window_days))
    base = 35 if finding["pattern_type"].startswith("Rapid") else 40
    return min(100, round(base + counterparty_points + amount_points + timing_points))


def _explanation(finding: dict, focus_label: str) -> str:
    if finding["pattern_type"] == "Annual committee-transfer activity shift":
        if finding.get("change_direction") == "decrease":
            comparison = (
                f"the comparison baseline was {finding['change_ratio']:.2f} times "
                "the current level"
            )
        else:
            comparison = (
                f"the current level was {finding['change_ratio']:.2f} times "
                "the comparison baseline"
            )
        return (
            f"{focus_label} had {finding['direction']} committee-transfer activity "
            f"in {finding['first_date'][:4]} where {comparison} "
            f"({finding['comparison_period']})."
        )
    if finding["pattern_type"].startswith("Repeated"):
        return (
            f"{focus_label} reported {int(finding['transaction_count'])} outbound "
            f"transfers of ${float(finding['common_amount']):,.2f} to "
            f"{int(finding['distinct_counterparties'])} committees between "
            f"{finding['first_date']} and {finding['last_date']}."
        )
    return (
        f"{focus_label} reported {int(finding['transaction_count'])} outbound "
        f"committee transfers totaling ${float(finding['total_amount']):,.2f} to "
        f"{int(finding['distinct_counterparties'])} committees between "
        f"{finding['first_date']} and {finding['last_date']}."
    )


def _format(conn: sqlite3.Connection, findings: list[dict], options: dict) -> List[Tuple]:
    if not findings:
        return []
    # Neither shared names nor penalties contribute to this detector's score.
    # Rank all candidates before fetching this display-only context.
    ranked = [(_score(finding, options["window_days"]), finding) for finding in findings]
    ranked.sort(key=lambda item: (-item[0], item[1]["first_date"], item[1]["pattern_type"]))
    focus_id = options["committee_id"]
    focus_label = _committee_name(conn, focus_id)
    penalty_context = _penalty_context(conn, focus_id)
    output = []
    for interest_score, finding in ranked[: options["max_rows"]]:
        counterparties = sorted(
            {
                value
                for value in (finding.get("counterparty_ids") or "").split(",")
                if value
            }
        )
        committee_ids = [focus_id, *counterparties]
        shared_people = _shared_people(
            conn,
            committee_ids,
            finding["first_date"],
            finding["last_date"],
        )
        direction = finding.get("direction", "outbound")
        comparison = finding.get("comparison_period", "")
        change_ratio = finding.get("change_ratio")
        explanation = _explanation(finding, focus_label)
        payload = {
            "pattern_type": finding["pattern_type"],
            "first_date": finding["first_date"],
            "last_date": finding["last_date"],
            "committee_ids": ", ".join(committee_ids),
            "transaction_ids": finding["transaction_ids"],
            "explanation": explanation,
            "interest_score": interest_score,
        }
        finding_id, review_action = review_action_html(META["key"], payload)
        output.append(
            (
                interest_score,
                finding["pattern_type"],
                finding["first_date"],
                finding["last_date"],
                focus_label,
                direction,
                int(finding["transaction_count"]),
                int(finding["distinct_counterparties"]),
                f"{float(finding['total_amount']):,.2f}",
                f"{float(finding['common_amount']):,.2f}"
                if finding.get("common_amount") is not None
                else "",
                comparison,
                f"{float(change_ratio):.2f}" if change_ratio is not None else "",
                shared_people,
                penalty_context,
                finding["transaction_ids"],
                explanation,
                finding_id,
                review_action,
            )
        )
    return output


def _query(form) -> List[Tuple]:
    options = _options(form or {})
    conn = connect_ro()
    conn.row_factory = sqlite3.Row
    try:
        _ensure_schema(conn)
        findings: list[dict] = []
        selected = options["pattern_type"]
        if selected in {"all", "outbound_burst"}:
            findings.extend(_outbound_bursts(conn, options))
        if selected in {"all", "repeated_amount"}:
            findings.extend(_repeated_amount_bursts(conn, options))
        if selected in {"all", "annual_shift"}:
            findings.extend(_annual_shifts(conn, options))
        return filter_excluded_rows(_format(conn, findings, options))
    finally:
        conn.close()


def run(form):
    return HEADERS, _query(form)


def export_headers(form):
    return HEADERS[:-1]


def export_rows(form) -> Iterable[Tuple]:
    return [row[:-1] for row in _query(form)]
