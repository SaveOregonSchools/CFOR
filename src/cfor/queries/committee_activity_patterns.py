"""Explainable burst and behavior-shift detectors for committee transfers."""

from __future__ import annotations

import math
import sqlite3
from collections import defaultdict
from datetime import date
from statistics import mean
from typing import Iterable, List, Tuple

from cfor.common import connect_ro, html_escape, parse_id_list
from cfor.cash_ledger import prepare_ledger
from cfor.queries import _pattern_tools as tools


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
    *tools.ASSESSMENT_HEADERS,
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
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, min(parsed, maximum))


def _to_float(value, default: float, minimum: float, maximum: float) -> float:
    try:
        parsed = float(value)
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

    {tools.controls(f)}
    <p class="hint">
      Burst windows roll forward from each reporting date. Annual shifts compare
      the same calendar dates across up to three earlier years of the same parity.
      A fallback uses the preceding three years. Missing years are listed and omitted.
      The date filter selects periods to review. Baselines can precede the start date.
      Penalties and shared names are context only.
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
        **tools.options(form or {}),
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
    if not {"committee_money_edges", "committee_filing_people"}.issubset(names):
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


def _bursts(conn, options, *, repeated):
    params = [options["committee_id"], options["min_amount"]]
    filters = ["e.source_committee_id = ?", "e.amount >= ?"]
    _date_filter("e", options, filters, params)
    where = " AND ".join(filters)
    label = "Repeated-amount outbound burst" if repeated else "Rapid outbound hub/spoke dispersal"
    rows = conn.execute(f"""
        WITH starts AS (
            SELECT DISTINCT e.transaction_date AS start_date,
                {"e.amount" if repeated else "NULL"} AS amount
            FROM temp.cfor_cash_flows e WHERE {where}
        )
        SELECT ? AS pattern_type,
            MIN(e.transaction_date) AS first_date, MAX(e.transaction_date) AS last_date,
            COUNT(*) AS transaction_count,
            COUNT(DISTINCT e.target_committee_id) AS distinct_counterparties,
            SUM(ROUND(e.amount * 100)) / 100.0 AS total_amount,
            s.amount AS common_amount,
            GROUP_CONCAT(DISTINCT e.target_committee_id) AS counterparty_ids,
            GROUP_CONCAT(e.evidence_ids) AS transaction_ids,
            GROUP_CONCAT(e.transaction_id) AS representatives,
            GROUP_CONCAT(e.match_status) AS statuses,
            SUM(e.purpose_kind = 'other') AS other_purposes,
            SUM(e.purpose_kind = 'unknown') AS unknown_purposes
        FROM starts AS s
        JOIN temp.cfor_cash_flows AS e ON {where}
         {"AND e.amount = s.amount" if repeated else ""}
         AND e.transaction_date BETWEEN s.start_date AND DATE(s.start_date, '+' || ? || ' days')
        GROUP BY s.start_date, s.amount
        HAVING COUNT(DISTINCT e.target_committee_id) >= ?
        ORDER BY total_amount DESC, first_date, common_amount
    """, [*params, label, *params, options["window_days"], options["min_counterparties"]])
    return [dict(row) for row in rows]


def _outbound_bursts(conn, options):
    return _bursts(conn, options, repeated=False)


def _repeated_amount_bursts(conn, options):
    return _bursts(conn, options, repeated=True)


def _metrics(rows):
    return {
        "amount": sum(round(r["amount"] * 100) for r in rows) / 100,
        "transactions": len(rows),
        "counterparties": len({r["counterparty"] for r in rows}),
    }


def _annual_shifts(conn: sqlite3.Connection, options: dict) -> list[dict]:
    # The extract bounds are independent of the selected committee's own activity.
    earliest, latest = conn.execute(
        "SELECT MIN(transaction_date), MAX(transaction_date) FROM committee_money_edges"
    ).fetchone()
    if not earliest:
        return []
    start = max(options["start_date"] or earliest, earliest)
    stop = min(options["end_date"] or latest, latest)
    by_year = defaultdict(list)
    for r in conn.execute("""
        SELECT *, CASE WHEN source_committee_id = :committee_id
                       THEN 'outbound' ELSE 'inbound' END AS direction,
                  CASE WHEN source_committee_id = :committee_id
                       THEN target_committee_id ELSE source_committee_id END AS counterparty
        FROM temp.cfor_cash_flows
        WHERE (source_committee_id = :committee_id OR target_committee_id = :committee_id)
          AND amount >= :min_amount
        ORDER BY transaction_date, edge_id
    """, options):
        by_year[(r["direction"], int(r["transaction_date"][:4]))].append(r)

    findings = []
    for (direction, year), annual in sorted(by_year.items()):
        current = [r for r in annual if start <= r["transaction_date"] <= stop]
        if not current:
            continue
        lower = max(f"{year}-01-01", start)[5:]
        upper = min(f"{year}-12-31", stop)[5:]
        # Require each comparison interval to lie inside the extract. Missing
        # activity is neither a zero nor evidence of a change on its own.
        for offsets in ((2, 4, 6), (1, 2, 3)):
            years = [year - n for n in offsets if f"{year-n}-{lower}" >= earliest]
            prior = {}
            for y in years:
                rows = [r for r in by_year.get((direction, y), [])
                        if lower <= r["transaction_date"][5:] <= upper]
                if rows:
                    prior[y] = _metrics(rows)
            if prior:
                break
        if not prior:
            continue
        values = _metrics(current)
        baseline = {key: mean(r[key] for r in prior.values()) for key in values}
        ratios = {key: max(value / baseline[key], baseline[key] / value)
                  for key, value in values.items() if value and baseline[key]}
        if not ratios:
            continue
        metric = max(ratios, key=ratios.get)
        ratio = ratios[metric]
        if ratio < options["change_multiple"]:
            continue
        change = "increase" if values[metric] >= baseline[metric] else "decrease"
        missing = [y for y in years if y not in prior]
        used = ", ".join(map(str, sorted(prior)))
        comparison = (
            f"{lower} through {upper} against the mean for {used}. "
            f"{metric.capitalize()} {change} from {baseline[metric]:,.2f} to {values[metric]:,.2f}."
        )
        if missing:
            comparison += f" No qualifying rows in {', '.join(map(str, sorted(missing)))}."
        if offsets[0] == 1:
            comparison += " No same-parity baseline."
        findings.append({
            "pattern_type": "Annual committee-transfer activity shift",
            "first_date": current[0]["transaction_date"],
            "last_date": current[-1]["transaction_date"],
            "transaction_count": values["transactions"],
            "distinct_counterparties": values["counterparties"],
            "total_amount": values["amount"], "common_amount": None,
            "counterparty_ids": ",".join({r["counterparty"] for r in current}),
            "transaction_ids": ",".join(r["evidence_ids"] for r in current),
            "representatives": ",".join(r["transaction_id"] for r in current),
            "statuses": ",".join(r["match_status"] for r in current),
            "other_purposes": sum(r["purpose_kind"] == "other" for r in current),
            "unknown_purposes": sum(r["purpose_kind"] == "unknown" for r in current),
            "direction": direction, "comparison_period": comparison,
            "change_ratio": ratio, "change_direction": change, "baseline_count": len(prior),
        })
    return findings


def _committee_name(conn: sqlite3.Connection, committee_id: str) -> str:
    return f"{tools.committee_name(conn, committee_id)} ({committee_id})"


def _shared_people(conn, committee_ids, first_date, last_date):
    return tools.shared_names(conn, committee_ids, first_date, last_date)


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
    if finding["pattern_type"].startswith("Annual"):
        ratio = finding["change_ratio"]
        points = (23 + min(40, max(0, ratio - 1) * 12) + finding["baseline_count"] * 4)
    else:
        elapsed = (date.fromisoformat(finding["last_date"]) -
                   date.fromisoformat(finding["first_date"])).days
        points = (24 + min(25, finding["distinct_counterparties"] * 4)
                  + min(15, math.log10(finding["total_amount"] + 1) * 3)
                  + 10 * max(0, 1 - elapsed / max(1, window_days)))
        if finding.get("common_amount"):
            points += 3
    return max(0, min(100, round(points + finding["support_points"])))


def _explanation(finding: dict, focus_label: str) -> str:
    if finding["pattern_type"].startswith("Annual"):
        return (
            f"{focus_label} had a {finding['change_ratio']:.2f}-fold "
            f"{finding['change_direction']} in {finding['direction']} activity in "
            f"{finding['first_date'][:4]}. Election schedules or missing coverage can affect comparisons."
        )
    amount = (f" of ${finding['common_amount']:,.2f} each" if finding.get("common_amount") else "")
    return (
        f"Reports show {finding['transaction_count']} outbound payments{amount} "
        f"from {focus_label} to {finding['distinct_counterparties']} committees. "
        "A regular distribution schedule could explain the timing."
    )


def _format(conn: sqlite3.Connection, findings: list[dict], options: dict) -> List[Tuple]:
    if not findings:
        return []
    focus_id = options["committee_id"]
    for row in findings:
        if "representatives" in row:
            representatives = sorted(tools.split_ids(row["representatives"]))
            if row["pattern_type"].startswith("Annual"):
                representatives = representatives[:100]  # Historical exclusion key only.
            row["legacy_ids"] = ", ".join(representatives)
            row["transaction_ids"] = ", ".join(sorted(tools.split_ids(row["transaction_ids"])))
        row["flow_ids"] = set(tools.split_ids(row["transaction_ids"]))
        row["committee_ids"] = ", ".join([focus_id, *sorted(set(tools.split_ids(row["counterparty_ids"])))])
        tools.assess(row)
        row["score"] = _score(row, options["window_days"])
    ranked = tools.eligible(META["key"], findings, options)
    ranked.sort(key=lambda r: (-r["score"], r["first_date"], r["pattern_type"], r["transaction_ids"]))
    selected = tools.group_ranked(ranked, options)
    people = tools.filing_index(conn, selected)
    focus_label = _committee_name(conn, focus_id)
    penalty_context = _penalty_context(conn, focus_id)
    output = []
    for row in selected:
        shared_people = _shared_people(
            people, tools.split_ids(row["committee_ids"]), row["first_date"], row["last_date"],
        )
        explanation = _explanation(row, focus_label)
        if row["pattern_type"].startswith("Annual"):
            reason = f"Largest change across amount, count or counterparties. {row['baseline_count']} baseline year(s)."
            follow_up = "Check the comparison years, election calendar and data coverage."
        else:
            reason = f"{row['distinct_counterparties']} counterparties and ${row['total_amount']:,.2f} in a rolling window."
            follow_up = "Compare prior schedules, purposes and each committee's reports."
        if shared_people:
            reason += tools.role_context(people, row)
        output.append((
            row["score"], row["pattern_type"], row["first_date"], row["last_date"],
            focus_label, row.get("direction", "outbound"), row["transaction_count"],
            row["distinct_counterparties"], f"{row['total_amount']:,.2f}",
            f"{row['common_amount']:,.2f}" if row.get("common_amount") is not None else "",
            row.get("comparison_period", ""),
            f"{row['change_ratio']:.2f}" if row.get("change_ratio") is not None else "",
            shared_people, penalty_context, row["transaction_ids"], explanation,
            *tools.assessment_columns(META["key"], row, explanation, reason, follow_up),
        ))
    return output


def _query(form) -> List[Tuple]:
    options = _options(form or {})
    conn = connect_ro()
    conn.row_factory = sqlite3.Row
    try:
        _ensure_schema(conn)
        prepare_ledger(conn)
        findings: list[dict] = []
        selected = options["pattern_type"]
        if selected in {"all", "outbound_burst"}:
            findings.extend(_outbound_bursts(conn, options))
        if selected in {"all", "repeated_amount"}:
            findings.extend(_repeated_amount_bursts(conn, options))
        if selected in {"all", "annual_shift"}:
            findings.extend(_annual_shifts(conn, options))
        return _format(conn, findings, options)
    finally:
        conn.close()


def run(form):
    return HEADERS, _query(form)


def export_headers(form):
    return HEADERS[:-1]


def export_rows(form) -> Iterable[Tuple]:
    return [row[:-1] for row in _query(form)]
