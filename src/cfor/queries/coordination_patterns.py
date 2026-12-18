"""Cross-committee timing and pass-through pattern detectors."""

from __future__ import annotations

import math
from collections import Counter
import re
import sqlite3
from datetime import date
from functools import cache
from typing import Iterable, List, Tuple

from cfor.common import connect_ro, html_escape, parse_id_list
from cfor.cash_ledger import prepare_ledger
from cfor.queries import _pattern_tools as tools


META = {
    "key": "coordination_patterns",
    "name": "Cross-Committee Coordination Patterns",
    "description": (
        "Find synchronized equal-amount transfers, converging funding bursts, "
        "and rapid pass-through/dispersal involving a selected committee. "
        "Timing and amount similarity are research clues, not proof of coordination."
    ),
    "trusted_html_columns": ["review_action"],
}

HEADERS = [
    "interest_score",
    "pattern_type",
    "first_date",
    "last_date",
    "focus_committee",
    "committee_a",
    "committee_b",
    "other_committees",
    "participant_count",
    "transaction_count",
    "inbound_or_common_amount",
    "outbound_or_total_amount",
    "amount_coverage_pct",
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
    ("all", "All available coordination patterns"),
    ("synchronized_equal", "Synchronized equal-amount transfers to one committee"),
    ("converging_burst", "Converging funding burst from multiple committees"),
    ("pass_through", "Rapid pass-through / dispersal"),
]


def _options_html(selected: str) -> str:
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
      <label style="flex:1 1 360px;">Pattern<br>
        <select name="pattern_type" style="width:100%;">{_options_html(f.get('pattern_type', 'all'))}</select>
      </label>
      <label>Start date<br><input type="date" name="start_date" value="{html_escape(f.get('start_date', ''))}"></label>
      <label>End date<br><input type="date" name="end_date" value="{html_escape(f.get('end_date', ''))}"></label>
    </div>
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap; align-items:end;">
      <label>Minimum transfer<br><input type="number" name="min_amount" value="{html_escape(f.get('min_amount', '500'))}" min="0" step="0.01" style="width:130px;"></label>
      <label>Window days<br><input type="number" name="window_days" value="{html_escape(f.get('window_days', '7'))}" min="0" max="90" style="width:110px;"></label>
      <label>Minimum source/target committees<br><input type="number" name="min_participants" value="{html_escape(f.get('min_participants', '3'))}" min="2" max="100" style="width:150px;"></label>
      <label>Minimum pass-through coverage<br><input type="number" name="min_coverage" value="{html_escape(f.get('min_coverage', '50'))}" min="0" max="1000" step="1" style="width:130px;"> %</label>
      <label>Maximum pass-through coverage<br><input type="number" name="max_coverage" value="{html_escape(f.get('max_coverage', '150'))}" min="1" max="5000" step="1" style="width:130px;"> %</label>
      <label>Maximum findings<br><input type="number" name="max_rows" value="{html_escape(f.get('max_rows', '250'))}" min="1" max="2000" style="width:110px;"></label>
    </div>
    {tools.controls(f)}
    <p class="hint">
      Equal amounts and close timing can reflect ordinary campaign schedules.
      The pass-through screen compares an incoming amount to other payments in the
      window. It cannot trace particular dollars. Shared names found on at least 20
      committees carry no weight. A filing service could explain a shared name.
      Each screen considers up to 10,000 windows before grouping.
    </p>
    """


def _options(form) -> dict:
    ids = parse_id_list((form or {}).get("committee_id", ""))
    if not ids:
        raise ValueError("A Committee ID is required.")
    selected = (form or {}).get("pattern_type", "all")
    if selected not in {value for value, _ in PATTERNS}:
        selected = "all"
    return {
        "focus_id": ids[0],
        "pattern_type": selected,
        **tools.options(form or {}),
        "start_date": ((form or {}).get("start_date") or "").strip(),
        "end_date": ((form or {}).get("end_date") or "").strip(),
        "min_amount": _to_float((form or {}).get("min_amount"), 500, 0, 1e9),
        "window_days": _to_int((form or {}).get("window_days"), 7, 0, 90),
        "min_participants": _to_int(
            (form or {}).get("min_participants"), 3, 2, 100
        ),
        "min_coverage": _to_float(
            (form or {}).get("min_coverage"), 50, 0, 1000
        ),
        "max_coverage": _to_float(
            (form or {}).get("max_coverage"), 150, 1, 5000
        ),
        "max_rows": _to_int((form or {}).get("max_rows"), 250, 1, 2000),
    }


def _ensure_schema(conn: sqlite3.Connection) -> None:
    present = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
        )
    }
    if not {"committee_money_edges", "committee_filing_people"}.issubset(present):
        raise RuntimeError(
            "Investigation data is unavailable. Run "
            ".venv\\Scripts\\python scripts\\build_investigation_data.py first."
        )


def _window_args(options):
    return dict(options, start=options["start_date"] or "0001-01-01",
                stop=options["end_date"] or "9999-12-31")


def _inbound(conn, options, *, equal):
    # A valid window has a payment involving the focus. Work backwards from
    # those payments to find possible start dates, then load each full window.
    label = ("Synchronized equal-amount transfers" if equal
             else "Converging committee-funding burst")
    rows = conn.execute(f"""
        WITH seeds AS (
            SELECT DISTINCT anchor.target_committee_id, e.transaction_date AS start_date,
                   {"e.amount" if equal else "NULL"} AS common_amount
            FROM temp.cfor_cash_flows AS anchor
            JOIN temp.cfor_cash_flows AS e
              ON e.target_committee_id = anchor.target_committee_id
             AND e.transaction_date BETWEEN DATE(anchor.transaction_date, '-' || :window_days || ' days')
                                      AND anchor.transaction_date
             AND e.transaction_date >= :start AND e.amount >= :min_amount
             {"AND e.amount = anchor.amount" if equal else ""}
            WHERE (anchor.source_committee_id = :focus_id OR anchor.target_committee_id = :focus_id)
              AND anchor.amount >= :min_amount AND anchor.transaction_date BETWEEN :start AND :stop
        )
        SELECT :label AS pattern_type, MIN(e.transaction_date) AS first_date,
            MAX(e.transaction_date) AS last_date,
            NULL AS committee_a_id, NULL AS committee_a_name,
            e.target_committee_id AS committee_b_id, MAX(e.target_committee_name) AS committee_b_name,
            GROUP_CONCAT(DISTINCT e.source_committee_id) AS other_committee_ids,
            COUNT(DISTINCT e.source_committee_id) + 1 AS participant_count,
            COUNT(*) AS transaction_count, s.common_amount AS inbound_amount,
            SUM(ROUND(e.amount * 100)) / 100.0 AS outbound_amount,
            NULL AS coverage_pct, GROUP_CONCAT(e.evidence_ids) AS transaction_ids,
            GROUP_CONCAT(e.transaction_id) AS representatives,
            GROUP_CONCAT(e.match_status) AS statuses,
            SUM(e.purpose_kind = 'other') AS other_purposes,
            SUM(e.purpose_kind = 'unknown') AS unknown_purposes
        FROM seeds AS s
        JOIN temp.cfor_cash_flows AS e
          ON e.target_committee_id = s.target_committee_id
         AND e.transaction_date BETWEEN s.start_date AND DATE(s.start_date, '+' || :window_days || ' days')
         AND e.transaction_date <= :stop AND e.amount >= :min_amount
         {"AND e.amount = s.common_amount" if equal else ""}
        GROUP BY s.target_committee_id, s.start_date, s.common_amount
        HAVING COUNT(DISTINCT e.source_committee_id) >= :min_participants
        ORDER BY outbound_amount DESC, first_date, committee_b_id, s.common_amount
        LIMIT 10000
    """, dict(_window_args(options), label=label))
    return [dict(r) for r in rows]


def _synchronized_equal(conn, options):
    return _inbound(conn, options, equal=True)


def _converging_bursts(conn, options):
    return _inbound(conn, options, equal=False)


def _pass_through(conn, options):
    rows = conn.execute("""
        WITH seeds AS (
            SELECT edge_id FROM temp.cfor_cash_flows
            WHERE (source_committee_id = :focus_id OR target_committee_id = :focus_id)
              AND transaction_date BETWEEN :start AND :stop AND amount >= :min_amount
            UNION
            SELECT incoming.edge_id
            FROM temp.cfor_cash_flows focus
            JOIN temp.cfor_cash_flows incoming
              ON incoming.target_committee_id = focus.source_committee_id
             AND incoming.transaction_date BETWEEN DATE(focus.transaction_date, '-' || :window_days || ' days')
                                               AND focus.transaction_date
             AND incoming.transaction_date >= :start AND incoming.amount >= :min_amount
             AND incoming.source_committee_id <> :focus_id
            WHERE focus.target_committee_id = :focus_id AND focus.amount >= :min_amount
              AND focus.transaction_date BETWEEN :start AND :stop
        )
        SELECT 'Rapid pass-through / dispersal' AS pattern_type,
            incoming.transaction_date AS first_date, MAX(outgoing.transaction_date) AS last_date,
            incoming.source_committee_id AS committee_a_id, incoming.source_committee_name AS committee_a_name,
            incoming.target_committee_id AS committee_b_id, incoming.target_committee_name AS committee_b_name,
            GROUP_CONCAT(DISTINCT outgoing.target_committee_id) AS other_committee_ids,
            COUNT(DISTINCT outgoing.target_committee_id) + 2 AS participant_count,
            COUNT(*) + 1 AS transaction_count, incoming.amount AS inbound_amount,
            SUM(ROUND(outgoing.amount * 100)) / 100.0 AS outbound_amount,
            100.0 * SUM(ROUND(outgoing.amount * 100)) / ROUND(incoming.amount * 100) AS coverage_pct,
            incoming.evidence_ids || ',' || GROUP_CONCAT(outgoing.evidence_ids) AS transaction_ids,
            incoming.transaction_id || ',' || GROUP_CONCAT(outgoing.transaction_id) AS representatives,
            GROUP_CONCAT(outgoing.edge_id) AS payout_ids,
            incoming.match_status || ',' || GROUP_CONCAT(outgoing.match_status) AS statuses,
            (incoming.purpose_kind = 'other') + SUM(outgoing.purpose_kind = 'other') AS other_purposes,
            (incoming.purpose_kind = 'unknown') + SUM(outgoing.purpose_kind = 'unknown') AS unknown_purposes,
            incoming.last_date < MIN(outgoing.first_date) AS ordered
        FROM seeds
        JOIN temp.cfor_cash_flows incoming ON incoming.edge_id = seeds.edge_id
        JOIN temp.cfor_cash_flows outgoing
          ON outgoing.source_committee_id = incoming.target_committee_id
         AND outgoing.target_committee_id <> incoming.source_committee_id
         AND outgoing.amount >= :min_amount
         AND outgoing.transaction_date BETWEEN incoming.transaction_date
                                           AND DATE(incoming.transaction_date, '+' || :window_days || ' days')
         AND outgoing.transaction_date <= :stop
        GROUP BY incoming.edge_id
        HAVING COUNT(DISTINCT outgoing.target_committee_id) >= :min_participants
           AND coverage_pct BETWEEN :min_coverage AND :max_coverage
        ORDER BY ABS(100.0 - coverage_pct), incoming.amount DESC, first_date, incoming.edge_id
        LIMIT 10000
    """, _window_args(options))
    return [dict(r) for r in rows]


def _committee_label(conn: sqlite3.Connection, committee_id: str | None, name=None) -> str:
    if not committee_id:
        return ""
    if name:
        cleaned = str(name).strip()
    else:
        cleaned = tools.committee_name(conn, committee_id)
    if re.search(rf"\(\s*{re.escape(str(committee_id))}\s*\)\s*$", cleaned):
        return cleaned
    return f"{cleaned} ({committee_id})"


def _shared_people(conn, committee_ids, first_date, last_date):
    return tools.shared_names(conn, committee_ids, first_date, last_date)


def _penalty_context(conn: sqlite3.Connection, committee_ids: list[str]) -> str:
    ids = sorted(set(committee_ids))
    if not ids:
        return ""
    placeholders = ",".join("?" for _ in ids)
    try:
        rows = conn.execute(
            f"""
            SELECT filer_id, COUNT(*), SUM(penalty_amount)
            FROM campaign_finance_penalties
            WHERE filer_id IN ({placeholders})
            GROUP BY filer_id
            ORDER BY filer_id
            """,
            ids,
        ).fetchall()
    except sqlite3.Error:
        return ""
    return "; ".join(
        f"Committee {row[0]}: {int(row[1])} notice(s), ${float(row[2] or 0):,.2f} listed"
        for row in rows
    )


def _score(row: dict, shared_people: bool, window_days: int) -> int:
    elapsed = (date.fromisoformat(row["last_date"]) - date.fromisoformat(row["first_date"])).days
    timing = 12 * max(0, 1 - elapsed / max(1, window_days))
    participants = min(18, max(0, int(row["participant_count"]) - 2) * 3)
    total = float(row.get("outbound_amount") or row.get("inbound_amount") or 0)
    amount = min(10, math.log10(total + 1) * 2)
    if row["pattern_type"].startswith("Rapid pass-through"):
        base = 30 + 15 * max(0, 1 - abs(row["coverage_pct"] - 100) / 100)
        if not row["ordered"]:
            timing = -8
        base -= min(18, row["competing"] * 5)
    elif row["pattern_type"].startswith("Synchronized"):
        base = 30
        if row.get("inbound_amount") in (500, 1000, 1500, 2000, 2500, 3000, 5000, 10000):
            base -= 7
    else:
        base = 22
    score = base + timing + participants + amount + row["support_points"] + (3 if shared_people else 0)
    return max(0, min(100, round(score)))


def _explanation(row: dict, a: str, b: str, others: list[str]) -> str:
    if row["pattern_type"].startswith("Rapid pass-through"):
        order = "The order is uncertain. " if not row["ordered"] else ""
        return (
            f"Reports show ${row['inbound_amount']:,.2f} from {a} to {b} and "
            f"${row['outbound_amount']:,.2f} from {b} to {len(others)} committees "
            f"({row['coverage_pct']:.1f}% of the inbound amount). "
            f"{order}Other receipts or existing balances could fund the payments."
        )
    term = (f" of ${row['inbound_amount']:,.2f} each"
            if row["pattern_type"].startswith("Synchronized") else "")
    return (
        f"Reports show {row['transaction_count']} payments{term} from {len(others)} "
        f"committees to {b}, totaling ${row['outbound_amount']:,.2f}. "
        "A shared fundraising deadline could explain the timing."
    )


def _format(conn: sqlite3.Connection, raw_rows: list[dict], options: dict) -> List[Tuple]:
    if not raw_rows:
        return []
    for row in raw_rows:
        row["other_ids"] = sorted(set(tools.split_ids(row.get("other_committee_ids"))))
        row["committee_ids"] = ", ".join(
            x for x in [row.get("committee_a_id"), row["committee_b_id"], *row["other_ids"]] if x
        )
        if "representatives" in row:
            row["legacy_ids"] = ", ".join(sorted(tools.split_ids(row["representatives"])))
            row["transaction_ids"] = ", ".join(sorted(tools.split_ids(row["transaction_ids"])))
        row["flow_ids"] = set(tools.split_ids(row["transaction_ids"]))
        row["payouts"] = tools.split_ids(row.get("payout_ids"))
        tools.assess(row)
    active = tools.eligible(META["key"], raw_rows, {})
    usage = Counter(payout for r in active for payout in r["payouts"])
    if options.get("queue"):
        active = [r for r in active if r["queue"] == options["queue"]]
    people = tools.filing_index(conn, active)
    common = tools.common_names(conn)
    for row in active:
        row["competing"] = max((usage[p] - 1 for p in row["payouts"]), default=0)
        row["shared"] = _shared_people(
            people, tools.split_ids(row["committee_ids"]), row["first_date"], row["last_date"],
        )
        row["uncommon"] = tools.uncommon_overlap(row["shared"], common)
        row["score"] = _score(row, row["uncommon"], options["window_days"])
    active.sort(key=lambda r: (-r["score"], r["first_date"], r["pattern_type"], r["transaction_ids"]))
    selected = tools.group_ranked(active, options)
    label = cache(_committee_label)
    focus_label = label(conn, options["focus_id"])
    output = []
    for row in selected:
        a = label(conn, row.get("committee_a_id"), row.get("committee_a_name"))
        b = label(conn, row["committee_b_id"], row.get("committee_b_name"))
        other_labels = [label(conn, value) for value in row["other_ids"]]
        explanation = _explanation(row, a, b, other_labels)
        reason = f"{row['participant_count']} committees and {row['transaction_count']} payments."
        if row["competing"]:
            reason += f" Up to {row['competing']} other incoming candidates share an outgoing payment."
        if row["shared"]:
            reason += (" Uncommon overlapping name." if row["uncommon"]
                       else " Frequently shared names receive no weight.")
            reason += tools.role_context(people, row)
        follow_up = "Check other receipts, balances, payment purposes and fundraising dates."
        output.append((
            row["score"], row["pattern_type"], row["first_date"], row["last_date"],
            focus_label, a, b, "; ".join(other_labels), row["participant_count"],
            row["transaction_count"],
            f"{row['inbound_amount']:,.2f}" if row.get("inbound_amount") is not None else "",
            f"{row['outbound_amount']:,.2f}" if row.get("outbound_amount") is not None else "",
            f"{row['coverage_pct']:.1f}" if row.get("coverage_pct") is not None else "",
            row["shared"], _penalty_context(conn, tools.split_ids(row["committee_ids"])),
            row["transaction_ids"], explanation,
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
        raw: list[dict] = []
        selected = options["pattern_type"]
        if selected in {"all", "synchronized_equal"}:
            raw.extend(_synchronized_equal(conn, options))
        if selected in {"all", "converging_burst"}:
            raw.extend(_converging_bursts(conn, options))
        if selected in {"all", "pass_through"}:
            raw.extend(_pass_through(conn, options))
        return _format(conn, raw, options)
    finally:
        conn.close()


def run(form):
    return HEADERS, _query(form)


def export_headers(form):
    return HEADERS[:-1]


def export_rows(form) -> Iterable[Tuple]:
    return [row[:-1] for row in _query(form)]
