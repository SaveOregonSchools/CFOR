"""Receipt-side analysis on a private SQLite connection. Money stays in integer cents."""

from __future__ import annotations

import re

from cfor.common import normalize_search_text
from cfor.queries._outside_elections import election_filter

TERRITORIES = {
    "puerto rico": "PR", "guam": "GU", "american samoa": "AS",
    "northern mariana islands": "MP", "us virgin islands": "VI",
    "u.s. virgin islands": "VI", "united states virgin islands": "VI",
}
STATES = set("""
    AK AL AR AZ CA CO CT DC DE FL GA HI IA ID IL IN KS KY LA MA MD ME MI MN MO
    MS MT NC ND NE NH NJ NM NV NY OH OK OR PA RI SC SD TN TX UT VA VT WA WI WV WY
    AS GU MP PR VI
""".split())
US = {"", "united states", "united states of america", "us", "usa", "u.s.", "u.s.a."}
UNKNOWN = {"unknown", "other", "none", "n/a", "not provided", "not disclosed", "unspecified"}


def place(state, country, miscellaneous):
    """Conservative classification of the contributor's reported address."""
    if miscellaneous:
        return "Unknown"
    state = (state or "").strip().upper()
    country = (country or "").strip()
    name = country.casefold()
    if name in US:
        return state if state in STATES else "Unknown"
    if name in TERRITORIES:
        code = TERRITORIES[name]
        return code if state in ("", code) else "Unknown"
    if state in STATES or name in UNKNOWN or not any(c.isalpha() for c in name):
        return "Unknown"
    return "International · " + country


OUTSIDE = "place NOT IN ('OR', 'Unknown')"
LOCATION = """CASE WHEN place = 'OR' THEN 'Oregon'
                   WHEN place = 'Unknown' THEN 'Unknown'
                   WHEN length(place) = 2 THEN 'Other US'
                   ELSE 'International' END"""
REGIONS = {
    "outside": OUTSIDE, "all": "1", "oregon": "place = 'OR'",
    "domestic": "length(place) = 2 AND place <> 'OR'",
    "international": "place LIKE 'International · %'", "unknown": "place = 'Unknown'",
}
# Fields available to an exact group drill. None of these names come from user SQL.
GROUP_FIELDS = {
    "source": ("contributor_id", "contributor", "contributor_type", "place"),
    "city": ("city", "place"),
    "place": ("place",),
}

MIX = f"""
    SUM(cents) total,
    SUM(CASE WHEN {OUTSIDE} THEN cents ELSE 0 END) outside,
    SUM(CASE WHEN place = 'OR' THEN cents ELSE 0 END) oregon,
    SUM(CASE WHEN length(place) = 2 AND place <> 'OR' THEN cents ELSE 0 END) other_us,
    SUM(CASE WHEN place LIKE 'International · %' THEN cents ELSE 0 END) international,
    SUM(CASE WHEN place = 'Unknown' THEN cents ELSE 0 END) unknown
"""
MATCHES = """
    SUM(cents * chosen) selected,
    SUM(chosen) receipts,
    COUNT(*) all_receipts
"""


def _ids(raw):
    ids = list(dict.fromkeys(re.split(r"[,;\s]+", raw.strip()))) if raw.strip() else []
    if len(ids) > 500 or any(not re.fullmatch("[0-9]+", item) for item in ids):
        raise ValueError("Enter up to 500 numeric filer IDs separated by spaces or commas.")
    return ids


def _selection(f, focus):
    region = f["region"]
    if region in STATES:
        conditions, params = ["place = ?"], [region]
    elif region in REGIONS:
        conditions, params = [REGIONS[region]], []
    else:
        raise ValueError("Choose a listed contributor location.")
    if f["contributor"]:
        conditions.append("instr(lower(contributor), lower(?)) > 0")
        params.append(f["contributor"])
    if f["book_type"]:
        conditions.append("contributor_type = ?")
        params.append(f["book_type"])
    for group in focus:
        for key, value in zip(GROUP_FIELDS[group[0]], group[1:]):
            conditions.append(f"{key} = ?")
            params.append(value)
    return " AND ".join(conditions), params


def prepare(conn, f, focus):
    """Materialize only the dated recipient scope. A source choice never drops the denominator."""
    conn.create_function("om_place", 3, place, deterministic=True)
    conditions = ["t.tran_date_iso BETWEEN ? AND ?", "t.subtype = ?", "t.amount_num > 0"]
    params = [f["start_date"], f["end_date"], f["subtype"]]
    ids = _ids(f["filer_ids"])
    if ids:
        conditions.append("t.FILER_ID IN (" + ",".join("?" for _ in ids) + ")")
        params.extend(ids)
    if f["filer_name"]:
        name = normalize_search_text(f["filer_name"])
        if not name:
            raise ValueError("Enter a committee name containing letters or numbers.")
        conditions.append("instr(t.filer_norm, ?) > 0")
        params.append(name)
    statement, bindings = election_filter(conn, f)
    conditions.append(statement)
    params += bindings

    # Older imports may lack country. A blank state then stays unknown.
    columns = {r[1].lower() for r in conn.execute("PRAGMA table_info(transactions)")}
    country = "t.source_country" if "source_country" in columns else "NULL"
    filename = "t.source_filename" if "source_filename" in columns else "NULL"
    line = "t.source_line_number" if "source_line_number" in columns else "NULL"
    # The connection is immutable. TEMP tables live only for the current query.
    base = f"""
        SELECT t.TRAN_ID transaction_id, t.ORIGINAL_ID original_id, t.tran_date_iso date,
               t.FILER_ID filer_id, t.FILER recipient,
               coalesce(t.CONTRIBUTOR_PAYEE_COMMITTEE_ID, '') contributor_id,
               coalesce(t.CONTRIBUTOR_PAYEE, '') contributor,
               coalesce(t.BOOK_TYPE, '') contributor_type,
               coalesce(t.CITY, '') city, t.STATE state, {country} country,
               om_place(t.STATE, {country}, t.is_misc_transaction) place,
               CAST(round(t.amount_num * 100) AS INTEGER) cents,
               t.filed_date_iso filed, t.TRAN_STATUS status,
               {filename} source_filename, {line} source_line_number
        FROM transactions t WHERE {" AND ".join(conditions)}
    """
    if f["view"] in ("trails", "ranking"):
        if f["view"] == "ranking":
            # Keep the full recipient scope for the direct-share denominator. Derive
            # the transfer subset from those exact receipts, including historical PAC status.
            conn.execute(f"CREATE TEMP TABLE om AS {base}", params)
            base, params = "SELECT * FROM om", []
        elif f["upstream_id"]:
            sender = f["upstream_id"]
            if not re.fullmatch("[0-9]+", sender):
                raise ValueError("Use one numeric sending committee ID.")
            base += " AND t.CONTRIBUTOR_PAYEE_COMMITTEE_ID = ?"
            params.append(sender)
        conn.execute(f"""
            CREATE TEMP TABLE transfers AS SELECT * FROM ({base})
            WHERE place = 'OR' AND contributor_id <> '' AND contributor_id <> filer_id
        """, params)
        _trails(conn, f, country)
        if f["view"] == "ranking":
            _rank(conn)
    else:
        where, selection = _selection(f, focus)
        conn.execute(f"""
            CREATE TEMP TABLE om AS SELECT *, CASE WHEN {where} THEN 1 ELSE 0 END chosen
            FROM ({base})
        """, selection + params)
        conn.execute(f"CREATE TEMP VIEW scoped AS SELECT *, {LOCATION} location FROM om")


def _trails(conn, f, country):
    """One reported receipt per trail. Never add the sender's funding to that amount."""
    conn.execute(f"""
        CREATE TEMP TABLE funding AS
        WITH incoming AS (
            SELECT t.FILER_ID id, t.tran_date_iso day,
                   CAST(round(t.amount_num * 100) AS INTEGER) cents,
                   om_place(t.STATE, {country}, t.is_misc_transaction) place
            FROM transactions t
            WHERE t.FILER_ID IN (SELECT DISTINCT contributor_id FROM transfers)
              AND t.tran_date_iso BETWEEN ? AND ?
              AND t.subtype = 'Cash Contribution' AND t.amount_num > 0
        ), days AS (
            SELECT id, day, SUM(cents) total,
                   SUM(CASE WHEN {OUTSIDE} THEN cents ELSE 0 END) outside
            FROM incoming GROUP BY id, day
        )
        SELECT id, day, SUM(total) OVER w running_total, SUM(outside) OVER w running_outside
        FROM days WINDOW w AS (PARTITION BY id ORDER BY day)
    """, [f["start_date"], f["end_date"]])
    conn.execute("CREATE UNIQUE INDEX temp.funding_days ON funding(id, day)")
    conn.execute(f"""
        CREATE TEMP TABLE paths AS SELECT * FROM ({TRAILS})
        WHERE (? = 0 OR prior_outside >= ?)
          AND (? = 0 OR prior_outside * 10000 >= prior_total * ?)
    """, [f["prior_cents"], f["prior_cents"], f["prior_points"], f["prior_points"]])


TRAILS = """
    SELECT t.transaction_id, t.date, t.filer_id, t.recipient, t.contributor_id,
           t.contributor, t.cents amount, u.running_outside upstream_outside,
           u.running_total upstream_total,
           100.0 * u.running_outside / u.running_total upstream_pct,
           p.running_outside prior_outside, p.running_total prior_total,
           t.source_filename, t.source_line_number
    FROM transfers t
    LEFT JOIN funding u ON u.id = t.contributor_id AND u.day = (
        SELECT MAX(day) FROM funding WHERE id = t.contributor_id)
    LEFT JOIN funding p ON p.id = t.contributor_id AND p.day = (
        SELECT MAX(day) FROM funding WHERE id = t.contributor_id AND day < t.date)
"""


def _rank(conn):
    """Aggregate each side independently so multiple transfers never multiply direct receipts."""
    conn.execute(f"""
        CREATE TEMP TABLE ranking AS
        WITH cash AS (
            SELECT filer_id, substr(MAX(date || recipient), 11) recipient,
                   COUNT(DISTINCT recipient) names_reported, {MIX}, SUM({OUTSIDE}) receipts
            FROM om GROUP BY filer_id
        ), links AS (
            SELECT filer_id, SUM(amount) linked, COUNT(*) transfers,
                   COUNT(DISTINCT contributor_id) senders
            FROM paths GROUP BY filer_id
        )
        SELECT filer_id, recipient, names_reported, outside, 100.0 * outside / total outside_pct,
               total, unknown, receipts, coalesce(linked, 0) linked,
               coalesce(transfers, 0) transfers, coalesce(senders, 0) senders
        FROM cash LEFT JOIN links USING (filer_id)
    """)


def query(f):
    view = f["view"]
    if view == "ranking":
        order = {"amount": "outside DESC, outside_pct DESC", "share": "outside_pct DESC, outside DESC",
                 "linked": "linked DESC, senders DESC, transfers DESC"}[f["sort"]]
        metric = "linked" if f["sort"] == "linked" else "outside"
        return f"""
            SELECT ROW_NUMBER() OVER (ORDER BY {order}, filer_id) rank, *
            FROM ranking WHERE {metric} > 0 OR ? ORDER BY rank
        """, [bool(f["filer_ids"])]
    if view == "trails":
        return "SELECT * FROM paths ORDER BY amount DESC, date DESC, transaction_id", []
    if view == "receipts":
        return """
            SELECT transaction_id, original_id, date, filed, status, filer_id, recipient,
                   contributor, contributor_id, contributor_type, city, state, country,
                   location, cents amount, source_filename, source_line_number FROM scoped WHERE chosen
            ORDER BY cents DESC, date DESC, transaction_id
        """, []
    if view in ("recipients", "timeline"):
        # Group by filer ID even when a committee changed names. Use the last
        # reported name in the period and flag multiple names for review.
        group = ("filer_id, substr(MAX(date || recipient), 11) recipient, "
                 "COUNT(DISTINCT recipient) names_reported" if view == "recipients"
                 else "substr(date, 1, 7) month")
        sql = f"""SELECT {group}, {MIX}, {MATCHES},
                         100.0 * SUM(cents * chosen) / SUM(cents) selected_pct,
                         100.0 * SUM(CASE WHEN {OUTSIDE} THEN cents ELSE 0 END) / SUM(cents) outside_pct
                  FROM om GROUP BY 1"""
        if view == "timeline":
            return sql + " ORDER BY month", []
        order = {"share": "selected_pct DESC, selected DESC", "amount": "selected DESC, selected_pct DESC",
                 "count": "receipts DESC, selected DESC"}[f["sort"]]
        return sql + f"""
            HAVING (receipts > 0 OR ?) AND selected >= ? AND selected * 10000 >= total * ?
            ORDER BY {order}, filer_id
        """, [bool(f["filer_ids"]), f["dollars_cents"], f["basis_points"]]
    cols = GROUP_FIELDS[{"sources": "source", "geography": "place", "cities": "city"}[view]]
    group = ", ".join(cols)
    return f"""
        SELECT {group}, location, SUM(cents) selected, COUNT(*) receipts,
               COUNT(DISTINCT filer_id) recipients, MIN(date) first_date, MAX(date) last_date
        FROM scoped WHERE chosen GROUP BY {group} HAVING recipients >= ?
        ORDER BY selected DESC, receipts DESC, {group}
    """, [2 if f["shared"] == "1" else 1]


def overview(conn, f):
    if f["view"] == "ranking":
        counts = dict(conn.execute("""
            SELECT COUNT(*) recipients, COUNT(CASE WHEN outside > 0 THEN 1 END) direct_count,
                   COUNT(CASE WHEN linked > 0 THEN 1 END) linked_count FROM ranking
        """).fetchone())
        metric = "linked_count" if f["sort"] == "linked" else "direct_count"
        counts["matched"] = counts["recipients" if f["filer_ids"] else metric]
        return counts
    if f["view"] == "trails":
        return dict(conn.execute("""
            SELECT COUNT(*) receipts, SUM(amount) total,
                   COUNT(DISTINCT contributor_id) senders, COUNT(DISTINCT filer_id) recipients
            FROM paths
        """).fetchone())
    result = dict(conn.execute(
        f"SELECT {MIX}, {MATCHES}, COUNT(DISTINCT filer_id) recipients FROM om"
    ).fetchone())
    result["states"] = {
        code: {"cents": cents, "count": n}
        for code, cents, n in conn.execute("""
            SELECT place, SUM(cents), COUNT(*) FROM om WHERE length(place) = 2 GROUP BY place
        """)
    }
    result["months"] = [dict(row) for row in conn.execute(f"""
        SELECT substr(date, 1, 7) month, {MIX}, COUNT(*) count FROM om GROUP BY 1 ORDER BY 1
    """)]
    return result
