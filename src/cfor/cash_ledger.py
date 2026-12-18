"""Reversible comparison of cash reports, shared by the research and case tools.

One row per candidate group, or per observation when the pairing is uncertain.
Only a unique reciprocal same-day pair earns the corroboration flag. A date
offset or combination is a possible explanation, never a verified transfer.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from itertools import groupby
from pathlib import Path
from secrets import token_hex
import sqlite3
from threading import Lock

from cfor.common import ReadOnlyConnection

WINDOW = 7
CASH_SQL = """((e.reporter_role = 'source' AND e.subtype = 'Cash Expenditure')
           OR (e.reporter_role = 'target' AND e.subtype = 'Cash Contribution'))"""


@dataclass(frozen=True, slots=True)
class Report:
    edge: int
    tid: str
    day: int
    cents: int
    sender: bool
    purpose: str
    values: tuple

    @property
    def iso(self):
        return date.fromordinal(self.day).isoformat()


@dataclass(frozen=True, slots=True)
class Group:
    status: str
    reports: tuple[Report, ...]
    alternatives: tuple[str, ...] = ()

    def total(self, sender):
        amounts = [r.cents for r in self.reports if r.sender == sender]
        return sum(amounts) if amounts else None


def reconcile_pair(rows: list[Report], window: int, known: bool):
    """Match one directed pair. Input sorted by day and then stable edge ID."""
    if not known:
        for r in rows:
            yield Group("cannot_evaluate", (r,))
        return
    if len(rows) == 1 or all(r.sender == rows[0].sender for r in rows):
        for r in rows:
            yield Group("unmatched", (r,))
        return

    # Track conflicts even for a report that another match could claim.
    sides = ([r for r in rows if not r.sender], [r for r in rows if r.sender])
    dates = [[r.day for r in side] for side in sides]
    direct = defaultdict(list)
    splits = {}
    competing = set()
    for anchor in rows:
        side = not anchor.sender
        lo = bisect_left(dates[side], anchor.day - window)
        hi = bisect_right(dates[side], anchor.day + window)
        seen = defaultdict(list)
        for part in sides[side][lo:hi]:
            if part.cents == anchor.cents:
                direct[anchor.edge].append(part)
            elif 0 < part.cents < anchor.cents:
                for earlier in seen.get(anchor.cents - part.cents, ()):
                    if part.day - earlier.day > window:
                        continue
                    triple = (anchor, earlier, part)
                    for item in triple:
                        if item.edge in splits:
                            competing.add(item.edge)
                        else:
                            splits[item.edge] = triple
                seen[part.cents].append(part)

    used = set()
    for r in rows:
        if r.edge in used:
            continue
        others = direct.get(r.edge, ())
        if others:
            if len(others) == 1 and len(direct[others[0].edge]) == 1:
                other = others[0]
                used.add(other.edge)
                yield Group("matched" if r.day == other.day else "possible", (r, other))
            else:
                yield Group("ambiguous", (r,), tuple(t.tid for t in others))
        elif r.edge in splits:
            triple = splits[r.edge]
            if any(t.edge in competing or t.edge in direct for t in triple):
                # Display one example, never assign the competing reports.
                yield Group("ambiguous", (r,), tuple(t.tid for t in triple if t.edge != r.edge))
            else:
                used.update(t.edge for t in triple)
                yield Group("combined", tuple(sorted(triple, key=lambda t: (t.day, t.edge))))
        else:
            yield Group("unmatched", (r,))


def groups(conn, window=WINDOW, *, start=date.min, end=date.max, committee="", purposes=False):
    """Read whole directed pairs within two windows, including boundary rivals."""
    columns = {row[1].lower() for row in conn.execute("PRAGMA main.table_info(committee_money_edges)")}
    if not columns:
        raise RuntimeError("Committee ledger unavailable. Run scripts/build_investigation_data.py first.")
    filers = None
    if conn.execute("PRAGMA main.table_info(filers)").fetchone():
        filers = {str(row[0]) for row in conn.execute("SELECT DISTINCT filer_id FROM main.filers")}
    elif not purposes:
        raise RuntimeError("Filer data unavailable. Rebuild the transaction database.")
    clauses = [CASH_SQL]
    args = []
    if start != date.min or end != date.max:
        clauses.append("e.transaction_date BETWEEN ? AND ?")
        args.extend((date.fromordinal(max(1, start.toordinal() - 2*window)).isoformat(),
                     date.fromordinal(min(date.max.toordinal(), end.toordinal() + 2*window)).isoformat()))
    if committee:
        clauses.append("(e.source_committee_id = ? OR e.target_committee_id = ?)")
        args.extend((committee, committee))
    purpose = "NULL"
    if purposes and "purpose_codes" in {
        row[1].lower() for row in conn.execute("PRAGMA main.table_info(transactions)")
    }:
        purpose = """CASE WHEN e.reporter_role = 'source' THEN
            (SELECT t.purpose_codes FROM main.transactions AS t WHERE t.TRAN_ID = e.transaction_id LIMIT 1)
            END"""
    # Legacy fixtures and older imports might only include a subset of optional fields.
    projection = ", ".join("e." + name if name in columns else "NULL"
                           for name in _REPORT_COLUMNS)
    cur = conn.cursor()
    cur.row_factory = None
    cur.execute(f"""SELECT {projection}, {purpose}
        FROM main.committee_money_edges e WHERE {' AND '.join(clauses)}
        ORDER BY e.source_committee_id,e.target_committee_id,e.transaction_date,e.edge_id""", args)
    for (source, target), pair in groupby(cur, key=lambda x: x[6:8]):
        known = filers is None or (source in filers and target in filers)
        rows = []
        for values in pair:
            code = str(values[-1] or "").strip().casefold()
            kind = "unknown" if not code else "contribution" if code == "cash contribution" else "other"
            cents = int((Decimal(str(values[10])) * 100).to_integral_value(rounding=ROUND_HALF_UP))
            rows.append(Report(values[0], values[1], date.fromisoformat(values[4]).toordinal(),
                               cents, values[14] == "source", kind, values[:-1]))
        yield from reconcile_pair(rows, window, known)


_REPORT_COLUMNS = (
    "edge_id", "transaction_id", "original_id", "transaction_status", "transaction_date",
    "filed_date", "source_committee_id", "target_committee_id", "source_committee_name",
    "target_committee_name", "amount", "subtype", "reporter_committee_id",
    "reporter_committee_name", "reporter_role", "attested_by_name", "filed_by_name",
    "source_line_number",
)


def _build(src, dest, schema):
    dest.execute(f"""CREATE TABLE {schema}.cfor_cash_flows (
        edge_id INTEGER PRIMARY KEY, transaction_id TEXT, original_id TEXT, transaction_status TEXT,
        transaction_date TEXT, filed_date TEXT, source_committee_id TEXT, target_committee_id TEXT,
        source_committee_name TEXT, target_committee_name TEXT, amount REAL, subtype TEXT,
        reporter_committee_id TEXT, reporter_committee_name TEXT, reporter_role TEXT,
        attested_by_name TEXT, filed_by_name TEXT, source_line_number INTEGER,
        corroborated_by_other_committee INTEGER, match_status TEXT, evidence_ids TEXT,
        first_date TEXT, last_date TEXT, source_total REAL, target_total REAL, purpose_kind TEXT,
        amount_frequency INTEGER, source_count INTEGER)""")
    dest.execute(f"""CREATE TABLE {schema}.cfor_cash_members (
        edge_id INTEGER, transaction_id TEXT, reporter_role TEXT, amount REAL, transaction_date TEXT)""")
    flows, members = [], []
    freq, count = Counter(), Counter()

    def flush():
        dest.executemany(f"INSERT INTO {schema}.cfor_cash_flows VALUES ({','.join('?'*28)})", flows)
        dest.executemany(f"INSERT INTO {schema}.cfor_cash_members VALUES (?,?,?,?,?)", members)
        flows.clear()
        members.clear()

    for group in groups(src, purposes=True):
        reports = group.reports
        representative = next((r for r in reports if r.sender), reports[0])
        data = list(representative.values)
        sent, received = group.total(True), group.total(False)
        amount = sent if sent is not None else received
        first, last = reports[0].iso, reports[-1].iso
        data[4], data[10] = first, amount / 100
        purposes = {r.purpose for r in reports if r.sender}
        purpose = "other" if "other" in purposes else (
            "contribution" if purposes == {"contribution"} else "unknown")
        flows.append((*data, int(group.status == "matched"), group.status,
                      ",".join(r.tid for r in reports), first, last,
                      None if sent is None else sent / 100, None if received is None else received / 100,
                      purpose, 0, 0))
        members.extend((representative.edge, r.tid, "source" if r.sender else "target",
                        r.cents / 100, r.iso) for r in reports)
        count[data[6]] += 1
        freq[data[6], data[10]] += 1
        if len(flows) >= 4096:
            flush()
    flush()
    dest.execute(f"CREATE INDEX {schema}.cash_source_amount ON cfor_cash_flows(source_committee_id,amount)")
    dest.executemany(f"""UPDATE {schema}.cfor_cash_flows SET amount_frequency=?,source_count=?
        WHERE source_committee_id=? AND amount=?""",
        ((n, count[source], source, amount) for (source, amount), n in freq.items()))
    for name, columns in (
        ("source", "source_committee_id,transaction_date"),
        ("target", "target_committee_id,transaction_date"),
        ("pair", "source_committee_id,target_committee_id,transaction_date"),
        ("date", "transaction_date"),
    ):
        dest.execute(f"CREATE INDEX {schema}.cash_{name} ON cfor_cash_flows({columns})")
    dest.execute(f"CREATE INDEX {schema}.cash_evidence ON cfor_cash_members(transaction_id)")
    dest.execute(f"CREATE INDEX {schema}.cash_group ON cfor_cash_members(edge_id)")


_lock = Lock()
_snapshot = None


def prepare_ledger(conn: sqlite3.Connection):
    """Expose indexed cash groups. Never modify the source or save review data.

    Immutable readers share one in-memory SQLite snapshot per process. ATTACH
    pins it for the lifetime of each query, even across a release replacement.
    Plain SQLite connections (including fixtures) use local temporary tables.
    Call before setting a restrictive authorizer or PRAGMA query_only.
    """
    global _snapshot
    if conn.execute("SELECT 1 FROM sqlite_temp_master WHERE name='cfor_cash_flows'").fetchone():
        return
    if not isinstance(conn, ReadOnlyConnection) or sqlite3.sqlite_version_info < (3, 7, 13) or (
        conn.execute("SELECT sqlite_compileoption_used('OMIT_SHARED_CACHE')").fetchone()[0]
    ):
        _build(conn, conn, "temp")
        return
    file = Path(conn.execute("PRAGMA database_list").fetchone()[2])
    stat = file.stat()
    key = (file, stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
    with _lock:
        if not _snapshot or _snapshot[0] != key:
            uri = f"file:cfor-{token_hex(16)}?mode=memory&cache=shared"
            owner = sqlite3.connect(uri, uri=True, check_same_thread=False)
            try:
                _build(conn, owner, "main")
                owner.commit()
            except BaseException:
                owner.close()
                raise
            if _snapshot:
                _snapshot[2].close()
            _snapshot = key, uri, owner
        conn.execute("ATTACH DATABASE ? AS cfor_snapshot", (_snapshot[1],))
    for name in ("cfor_cash_flows", "cfor_cash_members"):
        conn.execute(f"CREATE TEMP VIEW {name} AS SELECT * FROM cfor_snapshot.{name}")
