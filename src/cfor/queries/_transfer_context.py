"""Check the middle committee's own chronology and possible reversals."""

from collections import defaultdict
from datetime import date
from functools import lru_cache

from cfor.queries import _pattern_tools as tools
from cfor.queries._possible_reversals import possible_reversals


def annotate(conn, rows):
    """Keep original evidence IDs stable even if context changes on a later import."""
    if not rows or conn is None:
        return
    ids = sorted({row[k] for row in rows for k in ("edge_1", "edge_2")})
    dates = defaultdict(list)
    for start in range(0, len(ids), 900):
        batch = ids[start:start + 900]
        for edge, role, day in conn.execute(f"""
            SELECT edge_id, reporter_role, transaction_date FROM temp.cfor_cash_members
            WHERE edge_id IN ({','.join('?' for _ in batch)})
        """, batch):
            dates[edge, role].append(day)
    reversals = possible_reversals(conn, [
        tid for row in rows for tid in tools.split_ids(row["transaction_ids"])
    ])
    for row in rows:
        flags = [f"{tid} → {', '.join(reversals[tid])}"
                 for tid in tools.split_ids(row["transaction_ids"]) if tid in reversals]
        row["reversal"] = "; ".join(flags)
        if flags:
            row["quality"] += ". Possible refund or returned check (cash ID → candidate IDs) " + row["reversal"]
            row["queue"] = tools.EXPLANATIONS
        incoming = dates[row["edge_1"], "target"]
        outgoing = dates[row["edge_2"], "source"]
        if not incoming or not outgoing:
            row["quality"] += ". B lacks one or both sides of the sequence"
            continue
        # For a combined report, require every part of B's receipt to precede
        # every part of its payment. Context includes all component dates.
        row.update(receipt=max(incoming), payment=min(outgoing),
                   first_part=min(incoming), last_part=max(outgoing))
        gap = (date.fromisoformat(row["payment"]) - date.fromisoformat(row["receipt"])).days
        row["gap"] = gap
        row["quality"] += f". B reports receipt {row['receipt']} and spending {row['payment']}"
        if gap <= 0:
            row["quality"] += ". Receipt before spending is unconfirmed"


def adjustment(row):
    """A date-offset report can still establish what B itself actually filed."""
    if row.get("reversal"):
        return -25
    if (row["pattern_type"] != "Two-step path" or row["counts"]["ambiguous"]
            or row["counts"]["cannot_evaluate"]):
        return 0
    gap = row.get("gap")
    if gap is None:
        return -5
    if gap <= 0:
        return -12
    if not row["ordered"] or row["other_purposes"]:
        return 0
    if gap <= 7 and row["amount_similarity"] >= 90:
        return 16 if not row["counts"]["unmatched"] else 8
    if gap <= 14 and row["amount_similarity"] >= 90:
        return 7
    return 0


def add_background(conn, rows):
    """Show competing explanations only on retained leads, without raising their scores."""
    if conn is None or not rows:
        return
    statements = all(conn.execute(f"PRAGMA table_info({table})").fetchone()
                     for table in ("committee_statements", "committee_statement_people"))

    @lru_cache(maxsize=4096)
    def roles(committee, day):
        if not statements:
            return {}
        # Account for all approved statements, even those without a matching
        # person. Do not infer who controlled a committee on a changeover day.
        spans = conn.execute("""
            SELECT statement_id, effective_at, expiration_at, statement_type
            FROM committee_statements WHERE committee_id=? AND status='Approved'
              AND effective_at < date(?, '+1 day')
              AND (expiration_at IS NULL OR expiration_at > ? || ' 00:00')
        """, (committee, day, day)).fetchall()
        if len(spans) != 1:
            return {}
        sid, start, end, kind = spans[0]
        if (kind not in ("Original", "Amendment") or start > day + " 00:00"
                or (end and end[:10] <= day)):
            return {}
        people = {}
        for person, role in conn.execute("""
            SELECT person_name, role FROM committee_statement_people
            WHERE statement_id=? AND role IN ('Candidate','Controlling Candidate')
            ORDER BY role, person_name
        """, (sid,)):
            name = " ".join((person or "").split())
            if len(name.split()) > 1:
                people[name.casefold()] = (name, role, sid)
        return people

    for row in rows:
        facts = []
        for r in row.get("instances", [row]):
            a, b, c = r["a_id"], r["b_id"], r.get("c_id")
            day = r.get("payment") or r["last_date"]
            if c and not r.get("edge_3"):
                direct = conn.execute("""
                    SELECT m.transaction_id, m.transaction_date, m.amount
                    FROM temp.cfor_cash_flows f JOIN temp.cfor_cash_members m
                      ON m.edge_id=f.edge_id AND m.reporter_role='source'
                    WHERE f.source_committee_id=? AND f.target_committee_id=?
                      AND f.purpose_kind='contribution'
                      AND m.transaction_date BETWEEN date(?, '-30 days') AND date(?, '+30 days')
                    ORDER BY m.transaction_date, m.transaction_id LIMIT 4
                """, (a, c, day, day)).fetchall()
                if direct:
                    reports = ", ".join(f"#{tid} on {when} (${amount:,.2f})"
                                        for tid, when, amount in direct[:3])
                    facts.append(f"A ({a}) also reported direct support to C ({c}) within 30 days of {day}. "
                                 + reports + (" and more" if len(direct) > 3 else ""))
            for other in (a, c):
                if not other:
                    continue
                middle, peer = roles(b, day), roles(other, day)
                for key in sorted(middle.keys() & peer.keys()):
                    name, role, sid = middle[key]
                    _, other_role, other_sid = peer[key]
                    facts.append(f"On {day}, {name} appears as {role} for {b} (statement #{sid}) "
                                 f"and {other_role} for {other} (#{other_sid}). Verify identity and affiliation")
        if facts:
            row["quality"] += ". Context only. " + ". ".join(dict.fromkeys(facts)) + "."
