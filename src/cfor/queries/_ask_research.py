"""Read bounded evidence with application-owned joins, filters and arithmetic."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import sqlite3

from cfor.common import connect_ro, transaction_source
from cfor.queries import _ask_runs as runs
from cfor.queries._ask_plan import Plan, TOPICS, plan_question


_CONTRIBUTIONS = {
    "cash": ("Cash Contribution",),
    "in-kind": ("In-Kind Contribution",),
    "both": ("Cash Contribution", "In-Kind Contribution"),
}


@dataclass(frozen=True)
class Answer:
    plan: Plan
    question: str
    cohort: tuple[str, ...]
    summary: str
    headers: list[str]
    rows: list[tuple]


def _query(plan):
    """Build a query from a trusted Plan. Do not interpolate user-supplied values."""
    filters, args, notes = [], [], []

    def where(condition, *values):
        filters.append(condition)
        args.extend(values)

    def restrict(ids, field):
        if ids:
            where(field + " IN (" + ",".join("?" for _ in ids) + ")", *ids)

    def dates(field):
        if plan.start:
            where(field + " BETWEEN ? AND ?", plan.start, plan.end)

    def threshold(field):
        if plan.threshold:
            op, cents = plan.threshold
            where(f"ROUND({field} * 100) {op} ?", cents)
            basis = "Group" if plan.topic == "movement" else "Individual"
            notes.append(f"{basis} amounts {op} ${cents / 100:,.2f}")

    def build(source, projection, tail):
        clauses = " AND ".join(filters) or "1"
        sql = f"SELECT {projection} FROM {source} WHERE {clauses} {tail} LIMIT ?"
        return sql, [*args, plan.limit], notes

    topic = plan.topic
    if topic == "penalties":
        restrict(plan.ids, "filer_id")
        dates("final_order_date")
        threshold("penalty_amount")
        if plan.status:
            where("status = ?", plan.status)
            notes.append(plan.status)
        notes.append("Penalty notices by final order date. A case can be waived or closed without a violation.")
        return build("campaign_finance_penalties",
                     "filer_id, filer_name, case_number, violation, penalty_amount, status, final_order_date",
                     "ORDER BY final_order_date DESC, case_number DESC")

    if topic == "movement":
        if plan.start:
            # A group may straddle a narrow interval with no actual report in it.
            where("""last_date >= ? AND first_date <= ? AND EXISTS (
                SELECT 1 FROM temp.cfor_cash_members m WHERE m.edge_id=cfor_cash_flows.edge_id
                AND m.transaction_date BETWEEN ? AND ?
            )""", plan.start, plan.end, plan.start, plan.end)
        threshold("amount")
        if plan.ids:
            a = plan.ids[0]
            if len(plan.ids) == 2:
                b = plan.ids[1]
                pair = "(source_committee_id = ? AND target_committee_id = ?)"
                if plan.direction == "either":
                    where(f"({pair} OR {pair})", a, b, b, a)
                else:
                    where(pair, a, b)
            elif plan.direction == "from":
                where("source_committee_id = ?", a)
            elif plan.direction == "to":
                where("target_committee_id = ?", a)
            else:
                where("(source_committee_id = ? OR target_committee_id = ?)", a, a)
        notes.append("At least one cash report in the period. Includes all linked dates. "
                     "Possible and combined reports are candidate matches. Do not add the two sides.")
        return build("temp.cfor_cash_flows", """
            source_committee_id, source_committee_name, target_committee_id, target_committee_name,
            first_date, last_date, source_total AS reported_paid, target_total AS reported_received,
            ROUND(source_total - target_total, 2) AS paid_minus_received, match_status, evidence_ids,
            purpose_kind""", "ORDER BY first_date DESC, edge_id")

    if topic in {"received", "paid"}:
        incoming = topic == "received"
        side, other = ("target", "source") if incoming else ("source", "target")
        if plan.direction == "cohort":
            restrict(plan.ids, f"{side}_committee_id")
        elif plan.direction == "counterparty":
            where(f"{other}_committee_id = ?", plan.ids[0])
        elif plan.ids:
            where(f"{side}_committee_id = ?", plan.ids[0])
            if len(plan.ids) == 2:
                where(f"{other}_committee_id = ?", plan.ids[1])
        dates("transaction_date")
        threshold("amount")
        types = _CONTRIBUTIONS[plan.kind] if incoming else ("Cash Expenditure",)
        where("reporter_role = ?", side)
        restrict(types, "subtype")
        group = other if plan.direction == "rank_others" else side
        notes.append(f"Committee reports · {' + '.join(types)} · reporting side only. "
                     "An expenditure can be a purchase.")
        return build("committee_money_edges", f"""
            {group}_committee_id AS filer_id, MAX({group}_committee_name) AS filer,
            SUM(CAST(ROUND(amount * 100) AS INTEGER)) / 100.0 AS reported_amount,
            COUNT(*) AS report_count, MIN(transaction_id) AS sample_report_id""",
                     f"GROUP BY {group}_committee_id ORDER BY reported_amount DESC, filer_id")

    source = transaction_source({"record_scope": plan.scope})
    if topic == "amendments":
        current = "v_transactions_current_all" if plan.scope == "all" else source
        restrict(plan.ids, "t.filer_id")
        dates("t.tran_date_iso")
        threshold("t.amount_num")
        where("t.version_count > 1")
        if plan.original:
            where("t.original_id = ?", plan.original)
        notes.append(f"Latest record in {current} by effective date, compared with its original in transactions_all. "
                     "Blank original means missing or unknown. Select All records for terminal deletions.")
        return build(f"""{current} AS t LEFT JOIN transactions_all AS o
                     ON o.original_id = t.original_id AND o.filer_id = t.filer_id
                     AND o.tran_id = t.original_id AND o.tran_status = 'Original'""", """
                     t.filer_id, t.filer, t.original_id, t.tran_id AS latest_id, t.tran_status,
                     t.version_count, o.tran_date_iso AS original_date, t.tran_date_iso AS latest_date,
                     o.amount_num AS original_amount, t.amount_num AS latest_amount,
                     CASE WHEN t.is_deleted = 0 THEN ROUND(t.amount_num - o.amount_num, 2) END AS amount_change""",
                     "ORDER BY t.tran_date_iso DESC, t.tran_id")

    restrict(plan.ids, "filer_id")
    dates("tran_date_iso")
    threshold("amount_num")
    notes.append(f"Source {source} by effective transaction date. Blank amounts are unknown.")
    where("NULLIF(filer_id, '') IS NOT NULL")
    if topic in {"contributions", "donors"}:
        types = _CONTRIBUTIONS[plan.kind]
        restrict(types, "subtype")
        notes.append(" + ".join(types))
    elif topic == "expenses":
        where("subtype = 'Cash Expenditure'")
        notes.append("Cash expenditures only")
    if topic == "totals":
        notes.append("Gross receipts include non-contribution receipts, including refunds.")
        return build(source, """
            filer_id, MAX(filer) AS filer,
            SUM(CASE WHEN transaction_direction = 'money_in' THEN CAST(ROUND(amount_num * 100) AS INTEGER) END) / 100.0 AS gross_receipts,
            SUM(CASE WHEN transaction_direction = 'money_out' THEN CAST(ROUND(amount_num * 100) AS INTEGER) END) / 100.0 AS disbursements,
            SUM(CASE WHEN subtype IN ('Cash Contribution','In-Kind Contribution')
                     THEN CAST(ROUND(amount_num * 100) AS INTEGER) END) / 100.0 AS contributions,
            COUNT(*) AS report_count, COUNT(amount_num) AS known_amounts, MIN(tran_id) AS sample_report_id""",
                     "GROUP BY filer_id ORDER BY gross_receipts DESC, filer_id")
    aggregate = """
        SUM(CAST(ROUND(amount_num * 100) AS INTEGER)) / 100.0 AS total_amount,
        COUNT(*) AS report_count, COUNT(amount_num) AS known_amounts, MIN(tran_id) AS sample_report_id"""
    if topic == "contributions":
        return build(source, "filer_id, MAX(filer) AS filer, " + aggregate,
                     "GROUP BY filer_id ORDER BY total_amount DESC, filer_id")
    notes.append("Committee counterparties grouped by ID, others by normalized name. Shared names may combine people.")
    label = "payee" if topic == "expenses" else "donor"
    return build(source, f"""
        NULLIF(contributor_payee_committee_id, '') AS {label}_committee_id,
        MAX(contributor_payee) AS {label}, """ + aggregate,
                 f"""GROUP BY NULLIF(contributor_payee_committee_id, ''),
                     CASE WHEN NULLIF(contributor_payee_committee_id, '') IS NULL THEN contributor_payee_norm END
                     ORDER BY total_amount DESC, {label}_committee_id, {label}""")


def research(question, scope, previous=None, infer=None):
    try:
        with closing(connect_ro()) as conn:
            conn.set_progress_handler(runs.stopped, 10000)
            plan = plan_question(conn, question, scope, previous, infer)
            runs.check()
            if plan.topic == "movement":
                from cfor.cash_ledger import prepare_ledger
                prepare_ledger(conn)
                conn.set_progress_handler(runs.stopped, 10000)
            conn.execute("PRAGMA query_only = ON")
            if hasattr(conn, "setlimit"):
                conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1024 * 1024)
            sql, args, notes = _query(plan)
            headers, rows = runs.read(conn.execute(sql, args))
    except sqlite3.Error as exc:
        runs.check()
        raise ValueError(f"Could not read this source. Check the installed database. {exc}") from exc
    cohort = ()
    if headers[0].lower() == "filer_id":
        cohort = tuple(dict.fromkeys(str(row[0]) for row in rows if row[0]))
    period = f"{plan.start} through {plan.end}" if plan.start else "All dates"
    subjects = ", ".join(plan.ids) if plan.ids else "All filers"
    if plan.topic == "movement" and plan.ids:
        if len(plan.ids) == 2:
            subjects = (" ↔ " if plan.direction == "either" else " → ").join(plan.ids)
        elif plan.direction in {"to", "from"}:
            subjects = f"{plan.direction.title()} {subjects}"
    if plan.original:
        subjects += f" · Original ID {plan.original}"
    if plan.topic in {"received", "paid"} and plan.ids:
        if plan.direction == "counterparty":
            subjects = "Counterparty " + subjects
        elif plan.direction == "rank_others":
            subjects = f"Reporter {plan.ids[0]} grouped by counterparty"
        elif plan.direction != "cohort" and len(plan.ids) == 2:
            subjects = f"Reporter {plan.ids[0]} and counterparty {plan.ids[1]}"
    if len(subjects) > 160:
        subjects = f"{len(plan.ids)} prior filers"
    summary = [TOPICS[plan.topic], plan.route, subjects, period, *notes]
    if len(rows) == plan.limit:
        summary.append(f"Showing up to {plan.limit} rows")
    return Answer(plan, question, cohort, " · ".join(summary), headers, rows)
