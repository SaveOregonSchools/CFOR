"""Small, snapshot-specific committee directory for all ID pickers."""

import re
import sqlite3
import unicodedata
from collections import defaultdict
from contextlib import closing
from functools import lru_cache
from pathlib import Path

from cfor.common import connect_ro, current_db_path, normalize_search_text

LIMIT = 12
ID = re.compile(r"[0-9]{1,20}")


def _normalize(text):
    folded = unicodedata.normalize("NFKD", text.casefold())
    return normalize_search_text("".join(ch for ch in folded if not unicodedata.combining(ch)))


def _records(conn):
    """Use the optional imports when present. Never scan the underlying ledger."""
    known_ids = []
    filer_columns = {row[1] for row in conn.execute("PRAGMA table_info(filers)")}
    if {"filer_id", "filer"} <= filer_columns:
        last = "last_tran_date" if "last_tran_date" in filer_columns else "NULL"
        yield from conn.execute(f"SELECT filer_id, filer, {last}, 'filer', NULL FROM filers")
        known_ids.append("SELECT filer_id FROM filers WHERE filer_id IS NOT NULL")
    columns = {row[1] for row in conn.execute("PRAGMA table_info(committee_statements)")}
    if {"committee_id", "committee_name", "effective_at", "status", "committee_type"} <= columns:
        yield from conn.execute("""
            SELECT committee_id, committee_name, effective_at, 'statement', committee_type
            FROM committee_statements WHERE status = 'Approved'
            ORDER BY effective_at DESC, rowid DESC
        """)
        known_ids.append("SELECT committee_id FROM committee_statements "
                         "WHERE status = 'Approved' AND committee_id IS NOT NULL")
    edge_columns = {row[1] for row in conn.execute("PRAGMA table_info(committee_money_edges)")}
    if {"source_committee_id", "target_committee_id", "source_committee_name",
            "target_committee_name", "transaction_date", "reporter_role"} <= edge_columns:
        # A counterparty's description can disagree with a committee's own filings.
        # Only use it for IDs otherwise missing from this snapshot.
        known = " UNION ".join(known_ids) or "SELECT NULL WHERE 0"
        for side, reporter in (("source", "target"), ("target", "source")):
            yield from conn.execute(f"""
                SELECT {side}_committee_id, {side}_committee_name, MAX(transaction_date),
                       'transfer', NULL FROM committee_money_edges
                WHERE reporter_role = ? AND {side}_committee_id NOT IN ({known})
                GROUP BY 1, 2
            """, (reporter,))
    elif not known_ids:
        raise sqlite3.OperationalError("No committee directory")


@lru_cache(maxsize=1)
def _directory(signature):
    # Only campaign records are cached. No request terms or workspace data.
    records = defaultdict(list)
    with closing(connect_ro()) as conn:
        for key, name, date, source, kind in _records(conn):
            key = str(key).strip()
            if not ID.fullmatch(key) or not name:
                continue
            name = name.strip()
            if source == "transfer":
                name = name.removesuffix(f"({key})").strip()
            if name:
                records[key].append((date or "", source, name, kind))

    directory = {}
    for key, history in records.items():
        # Prefer self-reported names. Keep other spellings searchable under the
        # same ID without implying a current registration or merging namesakes.
        history.sort(key=lambda row: row[0], reverse=True)
        names = {}
        for _, _, name, _ in history:
            names.setdefault(_normalize(name), name)
        date, source, _, _ = next((row for row in history if row[1] == "filer"), history[0])
        info = dict(id=key, name=history[0][2], source=source)
        if date:
            info["last"] = date[:10]
        kind = next((row[3] for row in history if row[3]), None)
        if kind:
            info["type"] = kind
        directory[key] = (info, names)
    return directory


def _matches(directory, query):
    words = query.split()
    compact = "".join(words)
    for key, (info, names) in directory.items():
        if key.startswith(query):
            yield (0 if key == query else 1, len(key), key), info
            continue
        best = None
        for normalized, name in names.items():
            if normalized == query:
                score = 2
            elif normalized.startswith(query):
                score = 3
            elif query in normalized or compact in normalized.replace(" ", ""):
                score = 4
            elif all(word in normalized for word in words):
                score = 5
            else:
                continue
            alias = name != info["name"]
            # Distinguish namesakes by showing the most recent activity first.
            last = info.get("last", "").replace("-", "")
            recent = -int(last) if last.isdecimal() else 0
            rank = (score, alias, info["source"] != "filer", normalized, recent, key)
            if best is None or rank < best[0]:
                best = (rank, dict(info, alias=name) if alias else info)
        if best:
            yield best


def lookup(form):
    """Search by name or ID prefix, or resolve IDs from an existing filter."""
    if set(form) == {"ids"}:
        if len(form["ids"]) > 2200:
            raise ValueError
        ids = [value.strip() for value in form["ids"].split(",")]
        if len(ids) > 100 or not all(ID.fullmatch(value) for value in ids):
            raise ValueError
    elif set(form) == {"query"} and len(form["query"]) <= 120:
        query = _normalize(form["query"])
        if len(query) < 2 and not query.isdigit():
            return dict(results=[], more=False)
    else:
        raise ValueError
    path = Path(current_db_path())
    stat = path.stat()
    directory = _directory((path, stat.st_ino, stat.st_size, stat.st_mtime_ns))
    if "ids" in form:
        return dict(results=[directory[k][0] for k in dict.fromkeys(ids) if k in directory], more=False)
    hits = sorted(_matches(directory, query))
    return dict(results=[info for _, info in hits[:LIMIT]], more=len(hits) > LIMIT)
