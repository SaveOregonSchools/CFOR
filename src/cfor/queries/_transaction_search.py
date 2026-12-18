"""Shared SQL and row streaming for transaction explorers."""

from contextlib import closing

from cfor.common import normalize_name, normalize_search_text, parse_id_list, transaction_source
from cfor.queries._limits import row_limit


TRANSACTION_HEADERS = [
    "tran_id", "original_id", "tran_status", "tran_date_iso", "filer_id", "filer",
    "contributor_payee", "book_type", "subtype", "amount", "aggregate_amount",
    "transaction_direction", "contributor_payee_committee_id", "emp_name",
    "occupation", "city", "state", "zip5", "addr_line1", "addr_line2",
    "purpose_codes", "purpose_desc", "filed_date_iso", "source_line_number",
    "source_process_status", "is_deleted", "is_complete",
]
ADDRESS_HEADERS = [
    "addr_house_number", "addr_predir", "addr_street_name", "addr_street_type",
    "addr_postdir", "addr_unit_type", "addr_unit_number", "addr_parse_confidence",
]
TRANSACTION_COLUMNS = """
    TRAN_ID, ORIGINAL_ID, TRAN_STATUS, tran_date_iso, FILER_ID, FILER,
    CONTRIBUTOR_PAYEE, BOOK_TYPE, SUBTYPE, amount_num, aggregate_amount_num,
    transaction_direction, CONTRIBUTOR_PAYEE_COMMITTEE_ID, EMP_NAME, OCCPTN_TXT,
    CITY, STATE, zip5, ADDR_LINE1, ADDR_LINE2, PURPOSE_CODES, PURP_DESC,
    filed_date_iso, source_line_number, source_process_status, is_deleted, is_complete
"""
_RECENT_OFFSET = 20_000


def add_filer_date_amount_filters(clauses, params, form):
    ids = parse_id_list(form.get("filer_ids", ""))
    if ids:
        clauses.append("FILER_ID IN (" + ",".join("?" for _ in ids) + ")")
        params.extend(ids)

    filer = normalize_search_text(form.get("filer_name", ""))
    if filer:
        clauses.append("filer_norm LIKE ?")
        params.append(f"%{filer}%")

    for field, clause in (
        ("start_date", "tran_date_iso >= ?"),
        ("end_date", "tran_date_iso <= ?"),
        ("subtype", "SUBTYPE = ?"),
        ("direction", "transaction_direction = ?"),
    ):
        value = (form.get(field) or "").strip()
        if value:
            clauses.append(clause)
            params.append(value)

    for field, clause in (("min_amount", "amount_num >= ?"), ("max_amount", "amount_num <= ?")):
        try:
            value = float(form.get(field))
        except (TypeError, ValueError, OverflowError):
            continue
        clauses.append(clause)
        params.append(value)


def _use_text_indexes(conn, form):
    # Existing selective filters can find the rows without scanning a name index.
    if any(form.get(key) for key in (
        "filer_ids", "other_committee_ids", "start_date", "end_date", "house_number",
        "zip5", "min_amount", "max_amount",
    )):
        return False
    if not any(form.get(key) for key in (
        "contributor_payee", "full_address", "street_name", "city", "employer", "occupation",
    )):
        return False
    # Older databases without the current row identifier can still use LIKE.
    keys = [row[1] for row in conn.execute("PRAGMA table_info(transactions_all)") if row[5]]
    return keys == ["source_record_id"]


def like_predicate(column, indexed, count=1):
    """Match a fixed, module-supplied column against bound LIKE patterns."""
    match = " OR ".join([f"{column} LIKE ?"] * count)
    if not indexed:
        return f"({match})"
    if column == "addr_street_name":
        # The street is not the first column of the builder's address index.
        # Its entries do contain the record ID, which is a direct lookup key.
        return f"source_record_id IN (SELECT source_record_id FROM transactions_all WHERE {match})"
    # Evaluate even a long list of patterns once per distinct indexed value.
    # LIMIT -1 keeps SQLite from pushing LIKE below DISTINCT. Only the outer
    # query returns transactions, so the selected record scope is unchanged.
    return (
        f"{column} IN (SELECT {column} FROM "
        f"(SELECT DISTINCT {column} FROM transactions_all LIMIT -1) "
        f"WHERE {match})"
    )


def add_contributor_filter(clauses, params, form, indexed):
    raw = form.get("contributor_payee", "")
    text = normalize_search_text(raw)
    if text:
        name = normalize_name(raw) or text
        clauses.append(
            f"({like_predicate('contributor_payee_norm', indexed)} OR "
            f"{like_predicate('contributor_payee_name_norm', indexed)})"
        )
        params.extend([f"%{text}%", f"%{name}%"])


def format_money(value):
    if value is None:
        return None
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError, OverflowError):
        return value


def _recent_matches(conn, source, form, build_where, maximum):
    """Use a recent date range only if it can supply the entire requested result."""
    if maximum > 10_000 or any(form.get(key) for key in (
        "filer_ids", "other_committee_ids", "start_date", "end_date", "house_number", "zip5",
    )):
        return None
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'index' AND tbl_name = 'transactions_all' "
        "AND name IN ('idx_tran_date', 'idx_transactions_date')"
    ).fetchone():
        return None
    # For common names, cities or low amount thresholds, building a complete
    # candidate list can be more expensive than reading a few days in order.
    # Use direct predicates here, even if the fallback uses distinct values.
    where, params = build_where(form, indexed=False)
    recent = (
        "WHERE tran_date_iso >= (SELECT tran_date_iso FROM transactions_all "
        "ORDER BY tran_date_iso DESC LIMIT 1 OFFSET ?) "
        f"AND likely({where.removeprefix('WHERE ')})"
    )
    params.insert(0, _RECENT_OFFSET)
    probe = f"SELECT 1 FROM {source} AS transactions {recent} LIMIT 1 OFFSET ?"
    if conn.execute(probe, [*params, maximum - 1]).fetchone():
        # All ties at the cutoff stay in the range. Older or undated rows
        # necessarily sort below the requested results.
        return recent, params
    return None


def transaction_rows(connect, form, build_where, limit=None, *, address=False):
    """Stream sorted rows, closing the read handle even if an export stops early."""
    form = form or {}
    columns = TRANSACTION_COLUMNS + (", " + ", ".join(ADDRESS_HEADERS) if address else "")
    source = transaction_source(form)
    select = f"SELECT {columns} FROM {source} AS transactions"
    maximum = row_limit(form, limit)
    with closing(connect()) as conn:
        where, params = build_where(form, indexed=_use_text_indexes(conn, form))
        if params:
            recent = _recent_matches(conn, source, form, build_where, maximum)
            if recent:
                where, params = recent
        sql = f"{select} {where}"
        if not params:
            # Without a range SQLite favors a low-selectivity visibility index
            # and sorts millions of rows. Disjoint ranges let it merge ordered
            # date-index reads and stop at LIMIT. Keep NULLs and any dates
            # stored below empty text in older databases with mixed types.
            join = "AND" if where else "WHERE"
            sql = " UNION ALL ".join(
                f"{sql} {join} tran_date_iso {condition}"
                for condition in (">= ''", "< ''", "IS NULL")
            )
        sql += " ORDER BY tran_date_iso DESC, amount_num DESC, TRAN_ID DESC LIMIT ?"
        params.append(maximum)
        for row in conn.execute(sql, params):
            yield (*row[:9], format_money(row[9]), format_money(row[10]), *row[11:])
