"""Cross-committee timing and pass-through pattern detectors."""

from __future__ import annotations

import math
import re
import sqlite3
from datetime import date
from functools import cache
from typing import Iterable, List, Tuple

from cfor.common import connect_ro, html_escape, parse_id_list
from cfor.review_store import filter_excluded_rows, review_action_html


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
    <p class="hint">
      Equal amounts and close timing can have ordinary campaign explanations.
      “Pass-through” here means only that an inbound committee transfer was
      followed by rapid outbound transfers of a roughly comparable total.
      It does not claim concealment, common control, or a legal violation.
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
    if not {"v_committee_money_edges", "committee_filing_people"}.issubset(present):
        raise RuntimeError(
            "Investigation data is unavailable. Run "
            ".venv\\Scripts\\python scripts\\build_investigation_data.py first."
        )


def _date_clauses(alias: str, options: dict, params: list) -> list[str]:
    clauses = []
    if options["start_date"]:
        clauses.append(f"{alias}.transaction_date >= ?")
        params.append(options["start_date"])
    if options["end_date"]:
        clauses.append(f"{alias}.transaction_date <= ?")
        params.append(options["end_date"])
    return clauses


def _dedupe(rows: list[sqlite3.Row]) -> list[dict]:
    seen: set[tuple[str, ...]] = set()
    output = []
    for row in rows:
        ids = tuple(
            sorted({value for value in (row["transaction_ids"] or "").split(",") if value})
        )
        if not ids or ids in seen:
            continue
        seen.add(ids)
        value = dict(row)
        value["transaction_ids"] = ", ".join(ids)
        output.append(value)
    return output


def _synchronized_equal(conn: sqlite3.Connection, options: dict) -> list[dict]:
    seed_params: list[object] = [options["min_amount"]]
    seed_clauses = ["amount >= ?"]
    seed_clauses.extend(_date_clauses("v_committee_money_edges", options, seed_params))
    edge_params: list[object] = []
    edge_clauses = _date_clauses("e", options, edge_params)
    edge_sql = "\n         AND " + "\n         AND ".join(edge_clauses) if edge_clauses else ""
    params = [
        *seed_params,
        options["min_amount"],
        options["window_days"],
        *edge_params,
        options["min_participants"],
        options["focus_id"],
        options["focus_id"],
        options["max_rows"] * 5,
    ]
    rows = conn.execute(
        f"""
        WITH seeds AS (
            SELECT DISTINCT
                target_committee_id,
                transaction_date AS start_date,
                ROUND(amount, 2) AS common_amount
            FROM v_committee_money_edges
            WHERE {' AND '.join(seed_clauses)}
        )
        SELECT
            'Synchronized equal-amount transfers' AS pattern_type,
            MIN(e.transaction_date) AS first_date,
            MAX(e.transaction_date) AS last_date,
            NULL AS committee_a_id,
            NULL AS committee_a_name,
            e.target_committee_id AS committee_b_id,
            MAX(e.target_committee_name) AS committee_b_name,
            GROUP_CONCAT(DISTINCT e.source_committee_id) AS other_committee_ids,
            GROUP_CONCAT(DISTINCT e.source_committee_name) AS other_committee_names,
            COUNT(DISTINCT e.source_committee_id) + 1 AS participant_count,
            COUNT(*) AS transaction_count,
            s.common_amount AS inbound_amount,
            SUM(e.amount) AS outbound_amount,
            NULL AS coverage_pct,
            GROUP_CONCAT(DISTINCT e.transaction_id) AS transaction_ids
        FROM seeds AS s
        JOIN v_committee_money_edges AS e
          ON e.target_committee_id = s.target_committee_id
         AND ROUND(e.amount, 2) = s.common_amount
         AND e.amount >= ?
         AND e.transaction_date BETWEEN s.start_date
                                    AND DATE(s.start_date, '+' || ? || ' days')
         {edge_sql}
        GROUP BY s.target_committee_id, s.start_date, s.common_amount
        HAVING COUNT(DISTINCT e.source_committee_id) >= ?
           AND (
                e.target_committee_id = ?
                OR SUM(CASE WHEN e.source_committee_id = ? THEN 1 ELSE 0 END) > 0
           )
        ORDER BY SUM(e.amount) DESC, first_date
        LIMIT ?
        """,
        params,
    ).fetchall()
    return _dedupe(rows)


def _converging_bursts(conn: sqlite3.Connection, options: dict) -> list[dict]:
    seed_params: list[object] = [options["min_amount"]]
    seed_clauses = ["amount >= ?"]
    seed_clauses.extend(_date_clauses("v_committee_money_edges", options, seed_params))
    edge_params: list[object] = []
    edge_clauses = _date_clauses("e", options, edge_params)
    edge_sql = "\n         AND " + "\n         AND ".join(edge_clauses) if edge_clauses else ""
    params = [
        *seed_params,
        options["min_amount"],
        options["window_days"],
        *edge_params,
        options["min_participants"],
        options["focus_id"],
        options["focus_id"],
        options["max_rows"] * 5,
    ]
    rows = conn.execute(
        f"""
        WITH seeds AS (
            SELECT DISTINCT target_committee_id, transaction_date AS start_date
            FROM v_committee_money_edges
            WHERE {' AND '.join(seed_clauses)}
        )
        SELECT
            'Converging committee-funding burst' AS pattern_type,
            MIN(e.transaction_date) AS first_date,
            MAX(e.transaction_date) AS last_date,
            NULL AS committee_a_id,
            NULL AS committee_a_name,
            e.target_committee_id AS committee_b_id,
            MAX(e.target_committee_name) AS committee_b_name,
            GROUP_CONCAT(DISTINCT e.source_committee_id) AS other_committee_ids,
            GROUP_CONCAT(DISTINCT e.source_committee_name) AS other_committee_names,
            COUNT(DISTINCT e.source_committee_id) + 1 AS participant_count,
            COUNT(*) AS transaction_count,
            NULL AS inbound_amount,
            SUM(e.amount) AS outbound_amount,
            NULL AS coverage_pct,
            GROUP_CONCAT(DISTINCT e.transaction_id) AS transaction_ids
        FROM seeds AS s
        JOIN v_committee_money_edges AS e
          ON e.target_committee_id = s.target_committee_id
         AND e.amount >= ?
         AND e.transaction_date BETWEEN s.start_date
                                    AND DATE(s.start_date, '+' || ? || ' days')
         {edge_sql}
        GROUP BY s.target_committee_id, s.start_date
        HAVING COUNT(DISTINCT e.source_committee_id) >= ?
           AND (
                e.target_committee_id = ?
                OR SUM(CASE WHEN e.source_committee_id = ? THEN 1 ELSE 0 END) > 0
           )
        ORDER BY SUM(e.amount) DESC, first_date
        LIMIT ?
        """,
        params,
    ).fetchall()
    return _dedupe(rows)


def _pass_through(conn: sqlite3.Connection, options: dict) -> list[dict]:
    where_params: list[object] = [options["min_amount"]]
    clauses = ["incoming.amount >= ?"]
    clauses.extend(_date_clauses("incoming", options, where_params))
    out_params: list[object] = []
    out_date_clauses = _date_clauses("outgoing", options, out_params)
    out_date_sql = (
        "\n         AND " + "\n         AND ".join(out_date_clauses)
        if out_date_clauses
        else ""
    )
    params = [
            options["min_amount"],
            options["window_days"],
            *out_params,
            *where_params,
            options["min_participants"],
            options["min_coverage"],
            options["max_coverage"],
            options["focus_id"],
            options["focus_id"],
            options["focus_id"],
            options["max_rows"] * 5,
        ]
    rows = conn.execute(
        f"""
        SELECT
            'Rapid pass-through / dispersal' AS pattern_type,
            incoming.transaction_date AS first_date,
            MAX(outgoing.transaction_date) AS last_date,
            incoming.source_committee_id AS committee_a_id,
            incoming.source_committee_name AS committee_a_name,
            incoming.target_committee_id AS committee_b_id,
            incoming.target_committee_name AS committee_b_name,
            GROUP_CONCAT(DISTINCT outgoing.target_committee_id) AS other_committee_ids,
            GROUP_CONCAT(DISTINCT outgoing.target_committee_name) AS other_committee_names,
            COUNT(DISTINCT outgoing.target_committee_id) + 2 AS participant_count,
            COUNT(*) + 1 AS transaction_count,
            incoming.amount AS inbound_amount,
            SUM(outgoing.amount) AS outbound_amount,
            100.0 * SUM(outgoing.amount) / incoming.amount AS coverage_pct,
            incoming.transaction_id || ',' || GROUP_CONCAT(DISTINCT outgoing.transaction_id) AS transaction_ids
        FROM v_committee_money_edges AS incoming
        JOIN v_committee_money_edges AS outgoing
          ON outgoing.source_committee_id = incoming.target_committee_id
         AND outgoing.target_committee_id <> incoming.source_committee_id
         AND outgoing.amount >= ?
         AND outgoing.transaction_date BETWEEN incoming.transaction_date
                                           AND DATE(incoming.transaction_date, '+' || ? || ' days')
         {out_date_sql}
        WHERE {' AND '.join(clauses)}
        GROUP BY incoming.edge_id
        HAVING COUNT(DISTINCT outgoing.target_committee_id) >= ?
           AND 100.0 * SUM(outgoing.amount) / incoming.amount BETWEEN ? AND ?
           AND (
                incoming.source_committee_id = ?
                OR incoming.target_committee_id = ?
                OR SUM(CASE WHEN outgoing.target_committee_id = ? THEN 1 ELSE 0 END) > 0
           )
        ORDER BY ABS(100.0 - coverage_pct), incoming.amount DESC, first_date
        LIMIT ?
        """,
        params,
    ).fetchall()
    return _dedupe(rows)


def _committee_label(conn: sqlite3.Connection, committee_id: str | None, name=None) -> str:
    if not committee_id:
        return ""
    if name:
        cleaned = str(name).strip()
    else:
        row = conn.execute(
            "SELECT filer FROM filers WHERE filer_id = ?", (committee_id,)
        ).fetchone()
        cleaned = row[0] if row and row[0] else "Unknown committee"
    if re.search(rf"\(\s*{re.escape(str(committee_id))}\s*\)\s*$", cleaned):
        return cleaned
    return f"{cleaned} ({committee_id})"


def _shared_people(
    conn: sqlite3.Connection,
    committee_ids: list[str],
    first_date: str,
    last_date: str,
) -> str:
    ids = sorted(set(committee_ids))[:300]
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
    elapsed = max(
        0,
        (date.fromisoformat(row["last_date"]) - date.fromisoformat(row["first_date"])).days,
    )
    timing = 15 if window_days == 0 else 15 * max(0, 1 - elapsed / max(1, window_days))
    participant_points = min(20, max(0, int(row["participant_count"]) - 2) * 4)
    total = float(row.get("outbound_amount") or row.get("inbound_amount") or 0)
    amount_points = min(15, math.log10(total + 1) * 3)
    shared_points = 10 if shared_people else 0
    if row["pattern_type"].startswith("Rapid pass-through"):
        coverage_points = 20 * max(0, 1 - abs(float(row["coverage_pct"]) - 100) / 100)
        base = 35
    elif row["pattern_type"].startswith("Synchronized"):
        coverage_points = 10
        base = 40
    else:
        coverage_points = 0
        base = 30
    return min(100, round(base + timing + participant_points + amount_points + shared_points + coverage_points))


def _explanation(row: dict, a: str, b: str, others: list[str]) -> str:
    if row["pattern_type"].startswith("Rapid pass-through"):
        return (
            f"{a} sent ${float(row['inbound_amount']):,.2f} to {b}; within the "
            f"selected window {b} sent ${float(row['outbound_amount']):,.2f} "
            f"to {len(others)} other committees ({float(row['coverage_pct']):.1f}% "
            "of the inbound amount)."
        )
    if row["pattern_type"].startswith("Synchronized"):
        return (
            f"{len(others)} committees each sent ${float(row['inbound_amount']):,.2f} "
            f"to {b} between {row['first_date']} and {row['last_date']}."
        )
    return (
        f"{len(others)} committees sent {int(row['transaction_count'])} transfers "
        f"totaling ${float(row['outbound_amount']):,.2f} to {b} between "
        f"{row['first_date']} and {row['last_date']}."
    )


def _format(conn: sqlite3.Connection, raw_rows: list[dict], options: dict) -> List[Tuple]:
    if not raw_rows:
        return []
    # Shared names can change a score. Labels and penalty totals cannot.
    ranked = []
    for row in raw_rows:
        other_ids = sorted(
            {value for value in (row.get("other_committee_ids") or "").split(",") if value}
        )
        committee_ids = [
            value
            for value in [row.get("committee_a_id"), row.get("committee_b_id"), *other_ids]
            if value
        ]
        shared = _shared_people(
            conn, committee_ids, row["first_date"], row["last_date"]
        )
        interest_score = _score(row, bool(shared), options["window_days"])
        ranked.append((interest_score, row, shared, committee_ids, other_ids))
    ranked.sort(key=lambda item: (-item[0], item[1]["first_date"], item[1]["pattern_type"]))

    # Scope this cache to one result so database replacements need no invalidation.
    label = cache(_committee_label)
    focus_label = label(conn, options["focus_id"])
    output = []
    for interest_score, row, shared, committee_ids, other_ids in ranked[: options["max_rows"]]:
        a = label(conn, row.get("committee_a_id"), row.get("committee_a_name"))
        b = label(conn, row.get("committee_b_id"), row.get("committee_b_name"))
        other_labels = [label(conn, value) for value in other_ids]
        penalty_context = _penalty_context(conn, committee_ids)
        explanation = _explanation(row, a, b, other_labels)
        payload = {
            "pattern_type": row["pattern_type"],
            "first_date": row["first_date"],
            "last_date": row["last_date"],
            "committee_ids": ", ".join(committee_ids),
            "transaction_ids": row["transaction_ids"],
            "explanation": explanation,
            "interest_score": interest_score,
        }
        finding_id, action = review_action_html(META["key"], payload)
        output.append(
            (
                interest_score,
                row["pattern_type"],
                row["first_date"],
                row["last_date"],
                focus_label,
                a,
                b,
                "; ".join(other_labels),
                int(row["participant_count"]),
                int(row["transaction_count"]),
                f"{float(row['inbound_amount']):,.2f}" if row.get("inbound_amount") is not None else "",
                f"{float(row['outbound_amount']):,.2f}" if row.get("outbound_amount") is not None else "",
                f"{float(row['coverage_pct']):.1f}" if row.get("coverage_pct") is not None else "",
                shared,
                penalty_context,
                row["transaction_ids"],
                explanation,
                finding_id,
                action,
            )
        )
    return output


def _query(form) -> List[Tuple]:
    options = _options(form or {})
    conn = connect_ro()
    conn.row_factory = sqlite3.Row
    try:
        _ensure_schema(conn)
        raw: list[dict] = []
        selected = options["pattern_type"]
        if selected in {"all", "synchronized_equal"}:
            raw.extend(_synchronized_equal(conn, options))
        if selected in {"all", "converging_burst"}:
            raw.extend(_converging_bursts(conn, options))
        if selected in {"all", "pass_through"}:
            raw.extend(_pass_through(conn, options))
        return filter_excluded_rows(_format(conn, raw, options))
    finally:
        conn.close()


def run(form):
    return HEADERS, _query(form)


def export_headers(form):
    return HEADERS[:-1]


def export_rows(form) -> Iterable[Tuple]:
    return [row[:-1] for row in _query(form)]
