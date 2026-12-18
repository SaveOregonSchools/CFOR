"""Explainable committee-to-committee money-flow pattern detection."""

from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict
from itertools import product
import re
from typing import Iterable, List, Sequence, Tuple

from cfor.common import connect_ro, html_escape, parse_id_list
from cfor.cash_ledger import prepare_ledger
from cfor.queries import _pattern_tools as tools
from cfor.queries import _transfer_context as context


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
    *tools.ASSESSMENT_HEADERS,
    "finding_id",
    "review_action",
]
META["headers"] = HEADERS
META["trusted_html_columns"] = ["review_action"]


PATTERN_OPTIONS = [
    ("all", "All available patterns"),
    ("return_flow", "Return flows (A to B, then B to A)"),
    ("two_step", "Two-step paths (A to B to C)"),
    ("recurring", "Recurring two-step paths on independent dates"),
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
                f"{int(row[1]):,} legacy edges before cash reconciliation."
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

    {tools.controls(f)}
    <p class="hint"><b>Derived-data status:</b> {html_escape(_schema_summary())}</p>
    <p class="hint">
      Recurring paths require at least two separate report periods, each with
      ordered dates, at most 30 days between payments, at least 90% similarity
      and no contrary payment purpose. Common amounts are excluded from this screen.
      Two-step paths get more weight when B reports a receipt before a similar
      payment within 14 days. Possible refunds or returned checks within 180 days
      reduce priority. No amounts are subtracted. A shared name may reflect a
      filing service. Only names appearing for fewer than
      20 committees receive a small weight. Coinciding amounts, dates and names do
      not identify the source of funds. Penalties never increase the score.
      Each path type screens up to 12,000 candidates before scoring and
      grouping. Narrow the dates to inspect lower-ranked paths.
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
        **tools.options(form or {}),
        "start_date": (form.get("start_date") or "").strip(),
        "end_date": (form.get("end_date") or "").strip(),
        "min_amount": _to_float(form.get("min_amount"), 1000, 0, 1_000_000_000),
        "max_days": _to_int(form.get("max_days"), 180, 0, 1825),
        "min_similarity": _to_float(form.get("min_similarity"), 50, 0, 100),
        "max_rows": _to_int(form.get("max_rows"), 500, 1, 5000),
    }


def _paths(conn, options, pattern_type):
    """Bound each join by the selected dates and elapsed time.

    Same-day transfers have no known order. Edge IDs only suppress the reverse
    representation of a reciprocal pair, never decide whether a path exists.
    """
    cycle = pattern_type == "Three-committee cycle"
    reciprocal = pattern_type == "Return flow"
    end = "e3" if cycle else "e2"
    legs = ["e1", "e2", "e3"] if cycle else ["e1", "e2"]
    amounts = ", ".join(f"{e}.amount" for e in legs)

    def joined(field):
        return " || ',' || ".join(f"{e}.{field}" for e in legs)

    def count(test):
        return " + ".join(f"({e}.{test})" for e in legs)

    second = (
        "e2.target_committee_id = e1.source_committee_id"
        " AND (e2.transaction_date > e1.transaction_date OR e2.edge_id > e1.edge_id)"
        if reciprocal else "e2.target_committee_id <> e1.source_committee_id"
    )
    third = """
        JOIN temp.cfor_cash_flows e3
          ON e3.source_committee_id = e2.target_committee_id
         AND e3.target_committee_id = :focus_id
         AND e3.transaction_date BETWEEN e2.transaction_date
             AND DATE(e1.transaction_date, '+' || :max_days || ' days')
         AND e3.amount >= :min_amount
    """ if cycle else ""
    focus = ["e1.source_committee_id = :focus_id"]
    if not cycle:
        focus.append("e1.target_committee_id = :focus_id")
        if not reciprocal:
            focus.append("e2.target_committee_id = :focus_id")
    dates = []
    if options["start_date"]:
        dates.append("e1.transaction_date >= :start_date")
    if options["end_date"]:
        dates.append(f"{end}.transaction_date <= :end_date")
    date_sql = " AND " + " AND ".join(dates) if dates else ""
    # Seed each possible position of the focus committee separately, letting
    # SQLite use the indexed source or target for that branch.
    select = f"""
        SELECT
            :label AS pattern_type,
            e1.transaction_date AS first_date,
            {end}.transaction_date AS last_date,
            CAST(JULIANDAY({end}.transaction_date) - JULIANDAY(e1.transaction_date)
                AS INTEGER) AS elapsed_days,
            e1.source_committee_id AS a_id, e1.source_committee_name AS a_name,
            e1.target_committee_id AS b_id, e1.target_committee_name AS b_name,
            {"NULL" if reciprocal else "e2.target_committee_id"} AS c_id,
            {"NULL" if reciprocal else "e2.target_committee_name"} AS c_name,
            e1.amount AS amount_1, e2.amount AS amount_2,
            {"e3.amount" if cycle else "NULL"} AS amount_3,
            100.0 * MIN({amounts}) / MAX({amounts}) AS amount_similarity,
            e1.edge_id AS edge_1, e2.edge_id AS edge_2,
            {"e3.edge_id" if cycle else "NULL"} AS edge_3,
            {count("match_status = 'matched'")} AS corroborated_edges,
            {joined("match_status")} AS statuses,
            {joined("evidence_ids")} AS evidence,
            {count("purpose_kind = 'other'")} AS other_purposes,
            {count("purpose_kind = 'unknown'")} AS unknown_purposes,
            e2.amount_frequency AS amount_frequency, e2.source_count AS source_count,
            e1.last_date < e2.first_date
                {"AND e2.last_date < e3.first_date" if cycle else ""} AS ordered,
            MIN({", ".join(f"{e}.first_date" for e in legs)}) AS earliest_report,
            MAX({", ".join(f"{e}.last_date" for e in legs)}) AS latest_report
        FROM temp.cfor_cash_flows e1
        JOIN temp.cfor_cash_flows e2
          ON e2.source_committee_id = e1.target_committee_id
         AND {second}
         AND e2.transaction_date BETWEEN e1.transaction_date
             AND DATE(e1.transaction_date, '+' || :max_days || ' days')
         AND e2.amount >= :min_amount
        {third}
        WHERE e1.amount >= :min_amount {date_sql}
          AND 100.0 * MIN({amounts}) / MAX({amounts}) >= :min_similarity AND
    """
    union = " UNION ALL ".join(select + clause for clause in focus)
    return conn.execute(f"""
        SELECT * FROM ({union})
        ORDER BY ordered DESC, other_purposes, corroborated_edges DESC,
                 amount_similarity DESC, elapsed_days, first_date, edge_1, edge_2, edge_3
        LIMIT 12000
    """, dict(options, label=pattern_type)).fetchall()


def _return_flow_rows(conn, options):
    return _paths(conn, options, "Return flow")


def _two_step_rows(conn, options):
    return _paths(conn, options, "Two-step path")


def _cycle_rows(conn, options):
    return _paths(conn, options, "Three-committee cycle")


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
    value = tools.shared_names(conn, unique_committee_ids, first_date, last_date)
    cache[key] = value
    return value


def _evidence_ids(
    conn: sqlite3.Connection,
    edge_ids: Sequence[int],
) -> dict[int, str]:
    unique_ids = sorted({edge_id for edge_id in edge_ids if edge_id is not None})
    if not unique_ids:
        return {}
    result = {}
    for offset in range(0, len(unique_ids), 900):
        batch = unique_ids[offset:offset + 900]
        result.update(conn.execute(
            f"SELECT edge_id, evidence_ids FROM temp.cfor_cash_flows "
            f"WHERE edge_id IN ({','.join('?' for _ in batch)})", batch,
        ))
    return result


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


def _common_amount(row):
    n = row.get("source_count") or 0
    return (row["amount_2"] in (1000, 1500, 2000, 2500, 3000, 5000, 10000)
            or (n >= 10 and row["amount_frequency"] / n >= .10))


def _score(row, shared_person, max_days):
    base = {"Return flow": 30, "Two-step path": 20, "Three-committee cycle": 38,
            "Recurring two-step path": 46}[row["pattern_type"]]
    # A wider user-selected search should not make a six-month delay stronger.
    timing = 16 * max(0, 1 - row["elapsed_days"] / max(1, min(30, max_days)))
    timing = timing if row.get("ordered", True) else -8
    distinctiveness = -9 if _common_amount(row) else 5
    competition = min(16, 3 * row.get("competing", 0))
    return max(0, min(100, round(
        base + .2 * row["amount_similarity"] + timing + distinctiveness
        + (3 if shared_person else 0) + row["support_points"] - competition
        + context.adjustment(row)
    )))


def _recurring(rows):
    """Greedy earliest-finish selection maximizes the number of disjoint spans."""
    paths = defaultdict(list)
    for row in rows:
        if (row["pattern_type"] == "Two-step path" and row["ordered"]
                and row["elapsed_days"] <= 30 and row["amount_similarity"] >= 90
                and not row["other_purposes"] and not row.get("reversal") and not _common_amount(row)
                and not (row["counts"]["ambiguous"] or row["counts"]["cannot_evaluate"])):
            paths[(row["a_id"], row["b_id"], row["c_id"])].append(row)
    for instances in paths.values():
        chosen = []
        for row in sorted(instances, key=lambda r: (
                r["latest_report"], -r["amount_similarity"], r["elapsed_days"], r["edge_1"])):
            if not chosen or chosen[-1]["latest_report"] < row["earliest_report"]:
                chosen.append(row)
        if len(chosen) < 2:
            continue
        # The displayed amounts and elapsed days describe the first instance.
        repeated = dict(chosen[0])
        repeated.update(
            pattern_type="Recurring two-step path",
            last_date=chosen[-1]["last_date"],
            flow_ids=set().union(*(r["flow_ids"] for r in chosen)),
            transaction_ids=", ".join(r["transaction_ids"] for r in chosen),
            statuses=",".join(r["statuses"] for r in chosen),
            legacy_ids=None,
            corroborated_edges=sum(r["corroborated_edges"] for r in chosen),
            unknown_purposes=sum(r["unknown_purposes"] for r in chosen),
            instances=chosen,
        )
        tools.assess(repeated)
        verified = sum(r.get("gap", 0) > 0 for r in chosen)
        repeated["quality"] += f". B reports both steps in order in {verified} of {len(chosen)} periods"
        yield repeated


def _prior_paths(conn, rows):
    """Recover same-value legacy path IDs for exclusions across report grouping.

    A date-offset pair could previously appear with either report date. For
    split reports only the original full-value observation is comparable. A
    dismissal of a single smaller payment must not hide a changed amount.
    """
    changed = [r for r in rows if r["counts"]["combined"] or r["counts"]["possible"]]
    ids = sorted({edge for row in changed for edge in row["flow_ids"]})
    by_edge = defaultdict(list)
    for start in range(0, len(ids), 900):
        batch = ids[start:start + 900]
        for edge, day, reports in conn.execute(f"""
            SELECT m.edge_id, m.transaction_date, GROUP_CONCAT(m.transaction_id, ', ')
            FROM temp.cfor_cash_members m JOIN temp.cfor_cash_flows f ON m.edge_id = f.edge_id
            WHERE m.edge_id IN ({','.join('?' for _ in batch)}) AND m.amount = f.amount
            GROUP BY m.edge_id, m.transaction_date
        """, batch):
            by_edge[edge].append((day, reports))
    for row in changed:
        legs = [by_edge[row[k]] for k in ("edge_1", "edge_2", "edge_3") if row[k] is not None]
        row["prior_paths"] = [
            dict(first_date=instance[0][0], last_date=instance[-1][0],
                 transaction_ids=", ".join(report for _, report in instance))
            for instance in product(*legs)
        ]


def _ranked_candidates(conn, options, raw_rows):
    prepared = []
    for item in raw_rows:
        row = dict(item)
        row["flow_ids"] = {row[k] for k in ("edge_1", "edge_2", "edge_3") if row[k] is not None}
        row["committee_ids"] = ", ".join(str(row[k]) for k in ("a_id", "b_id", "c_id") if row[k])
        row["transaction_ids"] = ", ".join(tools.split_ids(row.get("evidence")))
        tools.assess(row)
        prepared.append(row)
    # A dismissed individual path should not be recycled as an independent repeat.
    excluded = tools.all_excluded_ids(META["key"])
    if excluded:
        _prior_paths(conn, prepared)
    available = tools.eligible(META["key"], prepared, {}, excluded=excluded)
    context.annotate(conn, available)
    usage = Counter(edge for r in available for edge in r["flow_ids"])
    if options.get("pattern_type") in {"all", "recurring"}:
        recurring = tools.eligible(META["key"], _recurring(available), {}, excluded=excluded)
        available = recurring if options["pattern_type"] == "recurring" else available + recurring

    people = tools.filing_index(conn, available)
    common = tools.common_names(conn)
    people_cache = {}
    ranked = []
    for row in available:
        if options.get("queue") and row["queue"] != options["queue"]:
            continue
        committees = tools.split_ids(row["committee_ids"])
        row["competing"] = max(0, max(usage[e] for e in row["flow_ids"]) - 1)
        hits = (_shared_filing_people(people, committees, occurrence["first_date"],
                                      occurrence["last_date"], people_cache)
                for occurrence in row.get("instances", [row]))
        row["shared"] = "; ".join(dict.fromkeys(
            name for names in hits for name in names.split("; ") if name
        ))
        row["uncommon"] = tools.uncommon_overlap(row["shared"], common)
        row["score"] = _score(row, row["uncommon"], options["max_days"])
        ranked.append(row)
    ranked.sort(key=lambda r: (-r["score"], r["first_date"], r["committee_ids"], r["transaction_ids"]))
    selected = tools.group_ranked(ranked, options, paths=True)
    for row in selected:
        row["role_context"] = tools.role_context(people, row) if row["shared"] else ""
    return selected


def _explanation(row):
    a = _committee_label(row["a_name"], row["a_id"])
    b = _committee_label(row["b_name"], row["b_id"])
    c = _committee_label(row["c_name"], row["c_id"]) if row["c_id"] else a
    text = (
        f"Reports show {a} to {b} (${row['amount_1']:,.2f}) and {b} to {c} "
        f"(${row['amount_2']:,.2f})"
    )
    if row["edge_3"] is not None:
        text += f" and {c} to {a} (${row['amount_3']:,.2f})"
    text += ". "
    if row.get("instances"):
        dates = ", ".join(f"{r['first_date']} to {r['last_date']}" for r in row["instances"])
        text += f"Amounts and timing describe the first of {len(row['instances'])} periods ({dates}). "
    if not row.get("ordered", True):
        text += "Report dates overlap. The order is uncertain. "
    return text + "Separate payments or ordinary expenses could explain the pattern."


def _format_rows(conn: sqlite3.Connection, raw_rows, options: dict) -> List[Tuple]:
    selected = _ranked_candidates(conn, options, raw_rows)
    context.add_background(conn, selected)
    edge_ids = [r[k] for r in selected if not r["transaction_ids"]
                for k in ("edge_1", "edge_2", "edge_3") if r[k] is not None]
    evidence = _evidence_ids(conn, edge_ids) if edge_ids else {}
    penalty_cache = {}
    formatted = []
    for row in selected:
        if not row["transaction_ids"]:
            row["transaction_ids"] = ", ".join(dict.fromkeys(
                tx for key in ("edge_1", "edge_2", "edge_3")
                for tx in tools.split_ids(evidence.get(row[key]))
            ))
        explanation = _explanation(row)
        reason = (
            f"{row['amount_similarity']:.1f}% amount similarity over {row['elapsed_days']} days. "
            f"Second payment amount appears in {row.get('amount_frequency', 0)} of "
            f"{row.get('source_count', 0)} outgoing groups for B across the ledger."
        )
        if row["competing"]:
            reason += f" Up to {row['competing']} other paths use one of these payments."
        if _common_amount(row):
            reason += " Common amounts receive less weight."
        if row["shared"]:
            reason += (" Uncommon overlapping name." if row["uncommon"]
                       else " Frequently shared names receive no weight.")
            reason += row["role_context"]
        if row.get("instances"):
            reason += f" {len(row['instances'])} periods have separate reports."
        follow_up = "Compare payment purposes, dates and bank records before linking the funds."
        if row.get("reversal"):
            reason += " A possible reversal lowers priority."
            follow_up = "Verify the original, refund, stop payment or replacement check. No amount has been subtracted."
        elif not row.get("instances") and context.adjustment(row) > 0:
            reason += f" B reports a similar payment {row['gap']} days after its receipt."
            follow_up = "Check B’s other receipts and spending in Rapid Transfer Review. Ask about scheduled gifts or designations."
        formatted.append((
            row["score"], row["pattern_type"], row["first_date"], row["last_date"],
            row["elapsed_days"], _committee_label(row["a_name"], row["a_id"]),
            _committee_label(row["b_name"], row["b_id"]),
            _committee_label(row["c_name"], row["c_id"]) if row["c_id"] else "",
            f"{row['amount_1']:,.2f}", f"{row['amount_2']:,.2f}",
            f"{row['amount_3']:,.2f}" if row["amount_3"] is not None else "",
            f"{row['amount_similarity']:.1f}", row["shared"], row["corroborated_edges"],
            row["transaction_ids"], explanation,
            _penalty_context(conn, tools.split_ids(row["committee_ids"]), penalty_cache),
            *tools.assessment_columns(META["key"], row, explanation, reason, follow_up),
        ))
    return formatted


def _query(form) -> List[Tuple]:
    options = _common_parameters(form or {})
    conn = connect_ro()
    conn.row_factory = sqlite3.Row
    try:
        _ensure_schema(conn)
        prepare_ledger(conn)
        raw_rows: list[sqlite3.Row] = []
        selected = options["pattern_type"]
        if selected in {"all", "return_flow"}:
            raw_rows.extend(_return_flow_rows(conn, options))
        if selected in {"all", "two_step", "recurring"}:
            raw_rows.extend(_two_step_rows(conn, options))
        if selected in {"all", "cycle"}:
            raw_rows.extend(_cycle_rows(conn, options))
        return _format_rows(conn, raw_rows, options)
    finally:
        conn.close()


def run(form):
    return HEADERS, _query(form)


def export_rows(form) -> Iterable[Tuple]:
    return [row[:-1] for row in _query(form)]


def export_headers(form):
    return HEADERS[:-1]
