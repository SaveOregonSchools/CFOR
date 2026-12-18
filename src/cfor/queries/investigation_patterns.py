"""Explainable committee-to-committee money-flow pattern detection."""

from __future__ import annotations

import sqlite3
import re
from typing import Iterable, List, Sequence, Tuple

from cfor.common import connect_ro, html_escape, parse_id_list
from cfor.review_store import filter_excluded_rows, review_action_html


META = {
    "key": "investigation_patterns",
    "name": "Investigation Patterns",
    "description": (
        "Find return flows, two-step money paths, and three-committee cycles. "
        "Results are leads for review, not findings of wrongdoing."
    ),
}

HEADERS = [
    "interest_score",
    "pattern_type",
    "first_date",
    "last_date",
    "elapsed_days",
    "committee_a",
    "committee_b",
    "committee_c",
    "amount_1",
    "amount_2",
    "amount_3",
    "amount_similarity_pct",
    "shared_filing_person",
    "corroborated_edges",
    "transaction_ids",
    "explanation",
    "penalty_context",
    "finding_id",
    "review_action",
]
META["headers"] = HEADERS
META["trusted_html_columns"] = ["review_action"]


PATTERN_OPTIONS = [
    ("all", "All available patterns"),
    ("return_flow", "Return flows (A to B, then B to A)"),
    ("two_step", "Two-step paths (A to B to C)"),
    ("cycle", "Three-committee cycles (A to B to C to A)"),
]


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


def _select_options(options, selected: str) -> str:
    rendered = []
    for value, label in options:
        selected_attr = " selected" if value == selected else ""
        rendered.append(
            f'<option value="{html_escape(value)}"{selected_attr}>'
            f"{html_escape(label)}</option>"
        )
    return "\n".join(rendered)


def _schema_summary() -> str:
    conn = None
    try:
        conn = connect_ro()
        row = conn.execute(
            """
            SELECT built_at, derived_row_count
            FROM cfor_derived_features
            WHERE feature_name = 'committee_money_flow'
            """
        ).fetchone()
        if row:
            built_at = str(row[0]).replace("T", " ").replace("Z", " UTC")
            return (
                f"Money-flow data built {built_at}; "
                f"{int(row[1]):,} canonical committee edges."
            )
    except sqlite3.Error:
        pass
    finally:
        if conn is not None:
            conn.close()
    return (
        "Investigation data has not been built for this database. Run "
        ".venv\\Scripts\\python scripts\\build_investigation_data.py first."
    )


def render_fields(form) -> str:
    f = form or {}
    committee_id = html_escape(f.get("committee_id", ""))
    start_date = html_escape(f.get("start_date", ""))
    end_date = html_escape(f.get("end_date", ""))
    min_amount = html_escape(f.get("min_amount", "1000"))
    max_days = html_escape(f.get("max_days", "180"))
    min_similarity = html_escape(f.get("min_similarity", "50"))
    max_rows = html_escape(f.get("max_rows", "500"))
    selected_pattern = f.get("pattern_type", "all")

    return f"""
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap; align-items:end;">
      <label style="flex:1 1 210px;"><b>Committee ID</b><br>
        <input type="text" name="committee_id" value="{committee_id}" required
               inputmode="numeric" placeholder="Required" style="width:100%;">
      </label>
      <label style="flex:1 1 300px;">Pattern<br>
        <select name="pattern_type" style="width:100%;">
          {_select_options(PATTERN_OPTIONS, selected_pattern)}
        </select>
      </label>
      <label>Start date<br><input type="date" name="start_date" value="{start_date}"></label>
      <label>End date<br><input type="date" name="end_date" value="{end_date}"></label>
    </div>

    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap; align-items:end;">
      <label>Minimum amount per edge<br>
        <input type="number" name="min_amount" value="{min_amount}" min="0" step="0.01" style="width:150px;">
      </label>
      <label>Maximum elapsed days<br>
        <input type="number" name="max_days" value="{max_days}" min="0" max="1825" style="width:140px;">
      </label>
      <label>Minimum amount similarity<br>
        <input type="number" name="min_similarity" value="{min_similarity}" min="0" max="100" step="1" style="width:140px;"> %
      </label>
      <label>Maximum findings<br>
        <input type="number" name="max_rows" value="{max_rows}" min="1" max="5000" style="width:120px;">
      </label>
    </div>

    <p class="hint"><b>Derived-data status:</b> {html_escape(_schema_summary())}</p>
    <p class="hint">
      The score ranks patterns for human review. A shared filing person is based on
      transaction attestations or a recorded Statement of Organization role active
      during the pattern dates. It does not establish a shared treasurer, common
      control, or a violation. Scoring combines the pattern type, amount
      similarity, time proximity, shared filing-person clues, and corroborating reports.
      Penalty notices are displayed only as context and never increase the score.
    </p>
    """


def _ensure_schema(conn: sqlite3.Connection) -> None:
    required = {"committee_money_edges", "committee_filing_people"}
    present = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    if not required.issubset(present):
        raise RuntimeError(
            "Investigation data is not available. Run "
            ".venv\\Scripts\\python scripts\\build_investigation_data.py "
            "and then run the query again."
        )


def _common_parameters(form) -> dict:
    ids = parse_id_list(form.get("committee_id", ""))
    if not ids:
        raise ValueError("A Committee ID is required.")

    pattern_type = form.get("pattern_type", "all")
    allowed_patterns = {value for value, _ in PATTERN_OPTIONS}
    if pattern_type not in allowed_patterns:
        pattern_type = "all"

    return {
        "focus_id": ids[0],
        "pattern_type": pattern_type,
        "start_date": (form.get("start_date") or "").strip(),
        "end_date": (form.get("end_date") or "").strip(),
        "min_amount": _to_float(form.get("min_amount"), 1000, 0, 1_000_000_000),
        "max_days": _to_int(form.get("max_days"), 180, 0, 1825),
        "min_similarity": _to_float(form.get("min_similarity"), 50, 0, 100),
        "max_rows": _to_int(form.get("max_rows"), 500, 1, 5000),
    }


def _date_clauses(first_alias: str, last_alias: str, options: dict, params: list) -> list[str]:
    clauses = []
    if options["start_date"]:
        clauses.append(f"{first_alias}.transaction_date >= ?")
        params.append(options["start_date"])
    if options["end_date"]:
        clauses.append(f"{last_alias}.transaction_date <= ?")
        params.append(options["end_date"])
    return clauses


def _return_flow_rows(conn: sqlite3.Connection, options: dict) -> list[sqlite3.Row]:
    params = [
        options["max_days"],
        options["min_similarity"],
        options["focus_id"],
        options["focus_id"],
        options["min_amount"],
        options["min_amount"],
    ]
    clauses = _date_clauses("e1", "e2", options, params)
    params.append(options["max_rows"] * 3)
    date_sql = " AND " + " AND ".join(clauses) if clauses else ""
    return conn.execute(
        f"""
        SELECT
            'Return flow' AS pattern_type,
            e1.transaction_date AS first_date,
            e2.transaction_date AS last_date,
            CAST(JULIANDAY(e2.transaction_date) - JULIANDAY(e1.transaction_date) AS INTEGER) AS elapsed_days,
            e1.source_committee_id AS a_id,
            e1.source_committee_name AS a_name,
            e1.target_committee_id AS b_id,
            e1.target_committee_name AS b_name,
            NULL AS c_id,
            NULL AS c_name,
            e1.amount AS amount_1,
            e2.amount AS amount_2,
            NULL AS amount_3,
            100.0 * MIN(e1.amount, e2.amount) / MAX(e1.amount, e2.amount) AS amount_similarity,
            e1.edge_id AS edge_1,
            e2.edge_id AS edge_2,
            NULL AS edge_3,
            e1.corroborated_by_other_committee + e2.corroborated_by_other_committee AS corroborated_edges
        FROM v_committee_money_edges AS e1
        JOIN v_committee_money_edges AS e2
          ON e2.source_committee_id = e1.target_committee_id
         AND e2.target_committee_id = e1.source_committee_id
         AND (
              e2.transaction_date > e1.transaction_date
              OR (e2.transaction_date = e1.transaction_date AND e2.edge_id > e1.edge_id)
         )
         AND JULIANDAY(e2.transaction_date) - JULIANDAY(e1.transaction_date)
             BETWEEN 0 AND ?
         AND 100.0 * MIN(e1.amount, e2.amount) / MAX(e1.amount, e2.amount) >= ?
        WHERE (e1.source_committee_id = ? OR e1.target_committee_id = ?)
          AND e1.amount >= ?
          AND e2.amount >= ?
          {date_sql}
        ORDER BY MIN(e1.amount, e2.amount) DESC, elapsed_days
        LIMIT ?
        """,
        params,
    ).fetchall()


def _two_step_rows(conn: sqlite3.Connection, options: dict) -> list[sqlite3.Row]:
    params = [
        options["max_days"],
        options["min_similarity"],
        options["focus_id"],
        options["focus_id"],
        options["focus_id"],
        options["min_amount"],
        options["min_amount"],
    ]
    clauses = _date_clauses("e1", "e2", options, params)
    params.append(options["max_rows"] * 3)
    date_sql = " AND " + " AND ".join(clauses) if clauses else ""
    return conn.execute(
        f"""
        SELECT
            'Two-step path' AS pattern_type,
            e1.transaction_date AS first_date,
            e2.transaction_date AS last_date,
            CAST(JULIANDAY(e2.transaction_date) - JULIANDAY(e1.transaction_date) AS INTEGER) AS elapsed_days,
            e1.source_committee_id AS a_id,
            e1.source_committee_name AS a_name,
            e1.target_committee_id AS b_id,
            e1.target_committee_name AS b_name,
            e2.target_committee_id AS c_id,
            e2.target_committee_name AS c_name,
            e1.amount AS amount_1,
            e2.amount AS amount_2,
            NULL AS amount_3,
            100.0 * MIN(e1.amount, e2.amount) / MAX(e1.amount, e2.amount) AS amount_similarity,
            e1.edge_id AS edge_1,
            e2.edge_id AS edge_2,
            NULL AS edge_3,
            e1.corroborated_by_other_committee + e2.corroborated_by_other_committee AS corroborated_edges
        FROM v_committee_money_edges AS e1
        JOIN v_committee_money_edges AS e2
          ON e2.source_committee_id = e1.target_committee_id
         AND e2.target_committee_id <> e1.source_committee_id
         AND (
              e2.transaction_date > e1.transaction_date
              OR (e2.transaction_date = e1.transaction_date AND e2.edge_id > e1.edge_id)
         )
         AND JULIANDAY(e2.transaction_date) - JULIANDAY(e1.transaction_date)
             BETWEEN 0 AND ?
         AND 100.0 * MIN(e1.amount, e2.amount) / MAX(e1.amount, e2.amount) >= ?
        WHERE (
              e1.source_committee_id = ?
              OR e1.target_committee_id = ?
              OR e2.target_committee_id = ?
        )
          AND e1.amount >= ?
          AND e2.amount >= ?
          {date_sql}
        ORDER BY MIN(e1.amount, e2.amount) DESC, elapsed_days
        LIMIT ?
        """,
        params,
    ).fetchall()


def _cycle_rows(conn: sqlite3.Connection, options: dict) -> list[sqlite3.Row]:
    params = [
        options["focus_id"],
        options["focus_id"],
        options["max_days"],
        options["min_similarity"],
        options["min_amount"],
        options["min_amount"],
        options["min_amount"],
    ]
    clauses = _date_clauses("e1", "e3", options, params)
    params.append(options["max_rows"] * 3)
    date_sql = " AND " + " AND ".join(clauses) if clauses else ""
    return conn.execute(
        f"""
        SELECT
            'Three-committee cycle' AS pattern_type,
            e1.transaction_date AS first_date,
            e3.transaction_date AS last_date,
            CAST(JULIANDAY(e3.transaction_date) - JULIANDAY(e1.transaction_date) AS INTEGER) AS elapsed_days,
            e1.source_committee_id AS a_id,
            e1.source_committee_name AS a_name,
            e1.target_committee_id AS b_id,
            e1.target_committee_name AS b_name,
            e2.target_committee_id AS c_id,
            e2.target_committee_name AS c_name,
            e1.amount AS amount_1,
            e2.amount AS amount_2,
            e3.amount AS amount_3,
            100.0 * MIN(e1.amount, e2.amount, e3.amount)
                / MAX(e1.amount, e2.amount, e3.amount) AS amount_similarity,
            e1.edge_id AS edge_1,
            e2.edge_id AS edge_2,
            e3.edge_id AS edge_3,
            e1.corroborated_by_other_committee
                + e2.corroborated_by_other_committee
                + e3.corroborated_by_other_committee AS corroborated_edges
        FROM v_committee_money_edges AS e1
        JOIN v_committee_money_edges AS e2
          ON e2.source_committee_id = e1.target_committee_id
         AND e2.target_committee_id <> e1.source_committee_id
         AND (
              e2.transaction_date > e1.transaction_date
              OR (e2.transaction_date = e1.transaction_date AND e2.edge_id > e1.edge_id)
         )
        JOIN v_committee_money_edges AS e3
          ON e3.source_committee_id = e2.target_committee_id
         AND e3.target_committee_id = ?
         AND (
              e3.transaction_date > e2.transaction_date
              OR (e3.transaction_date = e2.transaction_date AND e3.edge_id > e2.edge_id)
         )
        WHERE e1.source_committee_id = ?
          AND JULIANDAY(e3.transaction_date) - JULIANDAY(e1.transaction_date)
              BETWEEN 0 AND ?
          AND 100.0 * MIN(e1.amount, e2.amount, e3.amount)
              / MAX(e1.amount, e2.amount, e3.amount) >= ?
          AND e1.amount >= ?
          AND e2.amount >= ?
          AND e3.amount >= ?
          {date_sql}
        ORDER BY MIN(e1.amount, e2.amount, e3.amount) DESC, elapsed_days
        LIMIT ?
        """,
        params,
    ).fetchall()


def _committee_label(name, committee_id) -> str:
    cleaned_name = (name or "Unknown committee").strip()
    if committee_id and re.search(rf"\(\s*{re.escape(str(committee_id))}\s*\)\s*$", cleaned_name):
        return cleaned_name
    return f"{cleaned_name} ({committee_id})"


def _shared_filing_people(
    conn: sqlite3.Connection,
    committee_ids: Sequence[str],
    first_date: str,
    last_date: str,
    cache: dict[tuple[str, ...], str],
) -> str:
    unique_committee_ids = tuple(sorted(set(committee_ids)))
    key = (*unique_committee_ids, first_date, last_date)
    if key in cache:
        return cache[key]
    placeholders = ",".join("?" for _ in unique_committee_ids)
    rows = conn.execute(
        f"""
        SELECT MAX(person_name), COUNT(DISTINCT committee_id) AS committee_count
        FROM committee_filing_people
        WHERE relationship_type IN ('attester', 'statement_role')
          AND committee_id IN ({placeholders})
          AND first_transaction_date <= ?
          AND last_transaction_date >= ?
        GROUP BY person_name_norm
        HAVING COUNT(DISTINCT committee_id) > 1
        ORDER BY committee_count DESC, MAX(person_name)
        """,
        [*unique_committee_ids, last_date, first_date],
    ).fetchall()
    value = "; ".join(row[0] for row in rows if row[0])
    cache[key] = value
    return value


def _evidence_ids(
    conn: sqlite3.Connection,
    edge_ids: Sequence[int],
) -> dict[int, str]:
    unique_ids = sorted({edge_id for edge_id in edge_ids if edge_id is not None})
    if not unique_ids:
        return {}
    placeholders = ",".join("?" for _ in unique_ids)
    rows = conn.execute(
        f"""
        SELECT
            selected.edge_id,
            GROUP_CONCAT(observation.transaction_id)
        FROM committee_money_edges AS selected
        JOIN committee_money_edges AS observation
          ON observation.source_committee_id = selected.source_committee_id
         AND observation.target_committee_id = selected.target_committee_id
         AND observation.transaction_date = selected.transaction_date
         AND ABS(observation.amount - selected.amount) < 0.005
        WHERE selected.edge_id IN ({placeholders})
        GROUP BY selected.edge_id
        """,
        unique_ids,
    ).fetchall()
    return {row[0]: row[1] for row in rows}


def _penalty_context(
    conn: sqlite3.Connection,
    committee_ids: Sequence[str],
    cache: dict[tuple[str, ...], str],
) -> str:
    unique_ids = tuple(sorted({str(value) for value in committee_ids if value}))
    if unique_ids in cache:
        return cache[unique_ids]
    placeholders = ",".join("?" for _ in unique_ids)
    try:
        rows = conn.execute(
            f"""
            SELECT filer_id, COUNT(*), SUM(penalty_amount)
            FROM campaign_finance_penalties
            WHERE filer_id IN ({placeholders})
            GROUP BY filer_id
            ORDER BY filer_id
            """,
            unique_ids,
        ).fetchall()
    except sqlite3.Error:
        rows = []
    value = "; ".join(
        f"Committee {row[0]}: {int(row[1])} notice(s), ${float(row[2] or 0):,.2f}"
        for row in rows
    )
    cache[unique_ids] = value
    return value


def _score(row: sqlite3.Row, shared_person: bool, max_days: int) -> int:
    base = {
        "Return flow": 40,
        "Two-step path": 30,
        "Three-committee cycle": 50,
    }[row["pattern_type"]]
    similarity_points = 25 * float(row["amount_similarity"] or 0) / 100
    if max_days == 0:
        timing_points = 20 if row["elapsed_days"] == 0 else 0
    else:
        timing_points = 20 * max(0, 1 - (row["elapsed_days"] / max_days))
    shared_points = 10 if shared_person else 0
    edge_count = 3 if row["edge_3"] is not None else 2
    corroboration_points = 5 * row["corroborated_edges"] / edge_count
    return min(100, round(base + similarity_points + timing_points + shared_points + corroboration_points))


def _explanation(row: sqlite3.Row) -> str:
    a = _committee_label(row["a_name"], row["a_id"])
    b = _committee_label(row["b_name"], row["b_id"])
    if row["pattern_type"] == "Return flow":
        return (
            f"{a} reported ${row['amount_1']:,.2f} moving to {b}; "
            f"${row['amount_2']:,.2f} later moved back after "
            f"{row['elapsed_days']} day(s)."
        )
    c = _committee_label(row["c_name"], row["c_id"])
    if row["pattern_type"] == "Two-step path":
        return (
            f"{a} sent ${row['amount_1']:,.2f} to {b}; {b} sent "
            f"${row['amount_2']:,.2f} to {c} after {row['elapsed_days']} day(s)."
        )
    return (
        f"Money moved {a} to {b} (${row['amount_1']:,.2f}), then to {c} "
        f"(${row['amount_2']:,.2f}), then back to {a} "
        f"(${row['amount_3']:,.2f}) within {row['elapsed_days']} day(s)."
    )


def _format_rows(conn: sqlite3.Connection, raw_rows: list[sqlite3.Row], options: dict) -> List[Tuple]:
    # Score every candidate, including its date-sensitive shared-person clue.
    # Evidence IDs, penalties and review controls only serve the retained rows.
    people_cache: dict[tuple[str, ...], str] = {}
    ranked = []
    for row in raw_rows:
        committee_ids = [row["a_id"], row["b_id"]]
        if row["c_id"]:
            committee_ids.append(row["c_id"])
        shared_people = _shared_filing_people(
            conn,
            committee_ids,
            row["first_date"],
            row["last_date"],
            people_cache,
        )
        interest_score = _score(row, bool(shared_people), options["max_days"])
        a = _committee_label(row["a_name"], row["a_id"])
        b = _committee_label(row["b_name"], row["b_id"])
        ranked.append((interest_score, row, a, b, committee_ids, shared_people))
    ranked.sort(key=lambda item: (-item[0], item[1]["first_date"], item[2], item[3]))
    selected = ranked[: options["max_rows"]]
    selected_edge_ids = [
        candidate[1][key]
        for candidate in selected
        for key in ("edge_1", "edge_2", "edge_3")
        if candidate[1][key] is not None
    ]
    evidence = _evidence_ids(conn, selected_edge_ids)
    penalty_cache: dict[tuple[str, ...], str] = {}
    formatted = []
    for interest_score, row, a, b, committee_ids, shared_people in selected:
        edge_ids = [row["edge_1"], row["edge_2"], row["edge_3"]]
        transaction_ids = []
        for edge_id in edge_ids:
            if edge_id is None:
                continue
            for transaction_id in (evidence.get(edge_id) or "").split(","):
                if transaction_id and transaction_id not in transaction_ids:
                    transaction_ids.append(transaction_id)

        explanation = _explanation(row)
        transaction_id_text = ", ".join(transaction_ids)
        penalty_context = _penalty_context(conn, committee_ids, penalty_cache)
        payload = {
            "pattern_type": row["pattern_type"],
            "first_date": row["first_date"],
            "last_date": row["last_date"],
            "committee_ids": ", ".join(str(value) for value in committee_ids),
            "transaction_ids": transaction_id_text,
            "explanation": explanation,
            "interest_score": interest_score,
        }
        finding_id, review_action = review_action_html(
            META["key"], payload
        )
        formatted.append(
            (
                interest_score,
                row["pattern_type"],
                row["first_date"],
                row["last_date"],
                row["elapsed_days"],
                a,
                b,
                _committee_label(row["c_name"], row["c_id"]) if row["c_id"] else "",
                f"{row['amount_1']:,.2f}",
                f"{row['amount_2']:,.2f}",
                f"{row['amount_3']:,.2f}" if row["amount_3"] is not None else "",
                f"{row['amount_similarity']:.1f}",
                shared_people,
                row["corroborated_edges"],
                transaction_id_text,
                explanation,
                penalty_context,
                finding_id,
                review_action,
            )
        )

    return formatted


def _query(form) -> List[Tuple]:
    options = _common_parameters(form or {})
    conn = connect_ro()
    conn.row_factory = sqlite3.Row
    try:
        _ensure_schema(conn)
        raw_rows: list[sqlite3.Row] = []
        selected = options["pattern_type"]
        if selected in {"all", "return_flow"}:
            raw_rows.extend(_return_flow_rows(conn, options))
        if selected in {"all", "two_step"}:
            raw_rows.extend(_two_step_rows(conn, options))
        if selected in {"all", "cycle"}:
            raw_rows.extend(_cycle_rows(conn, options))
        return filter_excluded_rows(_format_rows(conn, raw_rows, options))
    finally:
        conn.close()


def run(form):
    return HEADERS, _query(form)


def export_rows(form) -> Iterable[Tuple]:
    return [row[:-1] for row in _query(form)]


def export_headers(form):
    return HEADERS[:-1]
