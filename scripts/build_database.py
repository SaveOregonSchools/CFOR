#!/usr/bin/env python3
r"""
Build a SQLite database from Oregon campaign finance transaction TXT/CSV data.

Recommended first run:
    python build_or_campaign_finance_db.py --input "C:\path\transactions.txt" --db "C:\path\oregon_campaign_finance.db" --scan-only

Full build:
    python build_or_campaign_finance_db.py --input "C:\path\transactions.txt" --db "C:\path\oregon_campaign_finance.db"

Useful options:
    --bad-dir "C:\path\bad_rows"
    --encoding utf-8-sig
    --replace
    --batch-size 50000
"""

import argparse
import csv
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from cfor.investigation_schema import create_investigation_tables


EXPECTED_HEADERS = [
    "TRAN_ID","ORIGINAL_ID","TRAN_DATE","TRAN_STATUS","FILER_ID","FILER",
    "CONTRIBUTOR_PAYEE","SUBTYPE","AMOUNT","AGGREGATE_AMOUNT",
    "CONTRIBUTOR_PAYEE_COMMITTEE_ID","ATTEST_BY_NAME","ATTEST_DATE",
    "REVIEW_BY_NAME","REVIEW_DATE","DUE_DATE","OCCPTN_LTR_DATE",
    "PYMT_SCHED_TXT","PURP_DESC","INTRST_RATE","CHECK_NBR","TRAN_STSFD_IND",
    "FILED_BY_NAME","FILED_DATE","ADDRBOOK_AGENT_NAME","BOOK_TYPE","TITLE_TXT",
    "OCCPTN_TXT","EMP_NAME","EMP_CITY","EMP_STATE","NOT_EMPLOYED",
    "SELF_EMPLOYED","ADDR_LINE1","ADDR_LINE2","CITY","STATE","ZIP",
    "ZIP_PLUS_FOUR","COUNTY","PURPOSE_CODES","EXP_DATE"
]

RAW_TABLE = "transactions_raw"
CLEAN_TABLE = "transactions"


# ----------------------------
# Normalization helpers
# ----------------------------

def blank_to_none(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    value = value.strip()
    return value if value != "" else None


def normalize_text(value: Optional[str]) -> Optional[str]:
    """
    Lowercase, trim, remove most punctuation, collapse spaces.
    Keeps letters/numbers/spaces.
    """
    value = blank_to_none(value)
    if value is None:
        return None
    value = value.lower()
    value = value.replace("&", " and ")
    value = re.sub(r"[^a-z0-9\s]", " ", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value or None


def normalize_name(value: Optional[str]) -> Optional[str]:
    value = normalize_text(value)
    if not value:
        return None

    # Drop common suffixes at the end. Keep conservative for now.
    parts = value.split()
    suffixes = {"jr", "sr", "ii", "iii", "iv", "v"}
    while parts and parts[-1] in suffixes:
        parts.pop()

    # Remove single-letter middle initials when they are not first/last.
    if len(parts) >= 3:
        parts = [p for i, p in enumerate(parts) if not (0 < i < len(parts)-1 and len(p) == 1)]

    return " ".join(parts) if parts else None


def normalize_state(value: Optional[str]) -> Optional[str]:
    value = blank_to_none(value)
    if not value:
        return None
    return value.upper().strip()


def zip5(value: Optional[str]) -> Optional[str]:
    value = blank_to_none(value)
    if not value:
        return None
    m = re.search(r"\d{5}", value)
    return m.group(0) if m else None


def parse_decimal(value: Optional[str]) -> Optional[float]:
    value = blank_to_none(value)
    if not value:
        return None
    cleaned = value.replace(",", "").replace("$", "").strip()
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = "-" + cleaned[1:-1]
    try:
        return float(Decimal(cleaned))
    except (InvalidOperation, ValueError):
        return None


DATE_FORMATS = [
    "%m/%d/%Y",
    "%m/%d/%Y %I:%M:%S %p",
    "%m/%d/%y",
    "%m/%d/%y %I:%M:%S %p",
]


def parse_date_iso(value: Optional[str], date_only: bool = False) -> Optional[str]:
    value = blank_to_none(value)
    if not value:
        return None

    for fmt in DATE_FORMATS:
        try:
            dt = datetime.strptime(value, fmt)
            return dt.date().isoformat() if date_only or fmt in ("%m/%d/%Y", "%m/%d/%y") else dt.isoformat(sep=" ")
        except ValueError:
            pass

    # Sometimes dates may arrive with single-digit month/day, which strptime handles,
    # but leave this fallback for unexpected ISO-ish values.
    try:
        dt = datetime.fromisoformat(value)
        return dt.date().isoformat() if date_only else dt.isoformat(sep=" ")
    except ValueError:
        return None


# ----------------------------
# Address parsing
# ----------------------------

STREET_TYPE_MAP = {
    "avenue": "ave", "ave": "ave", "av": "ave",
    "street": "st", "st": "st",
    "road": "rd", "rd": "rd",
    "drive": "dr", "dr": "dr",
    "lane": "ln", "ln": "ln",
    "boulevard": "blvd", "blvd": "blvd",
    "court": "ct", "ct": "ct",
    "circle": "cir", "cir": "cir",
    "place": "pl", "pl": "pl",
    "terrace": "ter", "ter": "ter",
    "way": "way",
    "loop": "loop",
    "highway": "hwy", "hwy": "hwy",
    "parkway": "pkwy", "pkwy": "pkwy",
    "trail": "trl", "trl": "trl",
    "view": "vw", "vw": "vw",
    "square": "sq", "sq": "sq",
    "plaza": "plz", "plz": "plz",
    "alley": "aly", "aly": "aly",
    "row": "row",
}

DIRECTION_MAP = {
    "n": "N", "north": "N",
    "s": "S", "south": "S",
    "e": "E", "east": "E",
    "w": "W", "west": "W",
    "ne": "NE", "northeast": "NE",
    "nw": "NW", "northwest": "NW",
    "se": "SE", "southeast": "SE",
    "sw": "SW", "southwest": "SW",
}

UNIT_TYPES = {
    "apt", "apartment", "unit", "ste", "suite", "spc", "space", "fl", "floor",
    "rm", "room", "#", "no"
}


def normalize_address_full(*parts: Optional[str]) -> Optional[str]:
    joined = " ".join([p.strip() for p in parts if blank_to_none(p)])
    if not joined:
        return None
    joined = joined.lower()
    joined = joined.replace("&", " and ")
    joined = re.sub(r"[.,]", " ", joined)
    joined = re.sub(r"\s+", " ", joined).strip()
    return joined or None


def parse_address(addr1: Optional[str], addr2: Optional[str]) -> Dict[str, Optional[str]]:
    """
    Lightweight, best-effort U.S. street-address parser.
    Not a replacement for USPS/CASS or libpostal, but useful for search columns.
    """
    raw = normalize_address_full(addr1, addr2)
    result = {
        "addr_house_number": None,
        "addr_predir": None,
        "addr_street_name": None,
        "addr_street_type": None,
        "addr_postdir": None,
        "addr_unit_type": None,
        "addr_unit_number": None,
        "addr_parse_confidence": "low",
        "addr_parse_notes": None,
    }
    if not raw:
        result["addr_parse_notes"] = "blank"
        return result

    if "po box" in raw or "p o box" in raw or raw.startswith("box "):
        result["addr_street_name"] = raw
        result["addr_parse_confidence"] = "po_box"
        result["addr_parse_notes"] = "po_box_or_mailbox"
        return result

    tokens = raw.split()
    if not tokens:
        result["addr_parse_notes"] = "blank_after_normalization"
        return result

    # House number
    if re.match(r"^\d+[a-z]?$", tokens[0]):
        result["addr_house_number"] = tokens.pop(0)
    else:
        result["addr_parse_notes"] = "no_leading_house_number"
        result["addr_street_name"] = raw
        return result

    # Predirectional
    if tokens and tokens[0] in DIRECTION_MAP:
        result["addr_predir"] = DIRECTION_MAP[tokens.pop(0)]

    # Unit extraction from remaining tokens
    unit_idx = None
    for i, tok in enumerate(tokens):
        tok_clean = tok.strip()
        if tok_clean in UNIT_TYPES or tok_clean.startswith("#"):
            unit_idx = i
            break

    street_tokens = tokens
    unit_tokens = []
    if unit_idx is not None:
        street_tokens = tokens[:unit_idx]
        unit_tokens = tokens[unit_idx:]

    if unit_tokens:
        first = unit_tokens[0]
        if first.startswith("#") and len(first) > 1:
            result["addr_unit_type"] = "#"
            result["addr_unit_number"] = first[1:]
        else:
            result["addr_unit_type"] = {
                "apartment": "apt",
                "suite": "ste",
                "unit": "unit",
                "space": "spc",
                "floor": "fl",
                "room": "rm",
            }.get(first, first)
            if len(unit_tokens) > 1:
                result["addr_unit_number"] = " ".join(unit_tokens[1:])

    # Postdirectional
    if street_tokens and street_tokens[-1] in DIRECTION_MAP:
        result["addr_postdir"] = DIRECTION_MAP[street_tokens.pop(-1)]

    # Street type
    if street_tokens and street_tokens[-1] in STREET_TYPE_MAP:
        result["addr_street_type"] = STREET_TYPE_MAP[street_tokens.pop(-1)]

    if street_tokens:
        result["addr_street_name"] = " ".join(street_tokens)

    confidence = "medium"
    if result["addr_house_number"] and result["addr_street_name"] and result["addr_street_type"]:
        confidence = "high"
    elif result["addr_house_number"] and result["addr_street_name"]:
        confidence = "medium"
    else:
        confidence = "low"

    result["addr_parse_confidence"] = confidence
    result["addr_parse_notes"] = None
    return result


# ----------------------------
# CSV scanning and import
# ----------------------------

def open_text(path: Path, encoding: str, errors: str = "strict"):
    return path.open("r", encoding=encoding, errors=errors, newline="")


def detect_working_encoding(path: Path, preferred_encoding: str, errors: str = "strict") -> str:
    """
    Try the preferred encoding first, then common encodings for Windows/public-data exports.
    cp1252 is often the right answer when UTF-8 fails on bytes like 0xbf.
    """
    candidates = []
    for enc in [preferred_encoding, "utf-8-sig", "utf-8", "cp1252", "latin-1"]:
        if enc and enc not in candidates:
            candidates.append(enc)

    sample_size = 1024 * 1024  # 1 MB sample
    raw = path.open("rb").read(sample_size)

    for enc in candidates:
        try:
            raw.decode(enc, errors=errors)
            return enc
        except UnicodeDecodeError:
            continue

    # latin-1 should always decode, but keep a final fallback.
    return "latin-1"


def scan_csv(
    input_path: Path,
    bad_dir: Path,
    encoding: str,
    delimiter: str,
    quotechar: str,
    expected_headers: List[str],
    encoding_errors: str = "strict",
) -> Dict:
    bad_dir.mkdir(parents=True, exist_ok=True)
    bad_rows_path = bad_dir / "bad_rows.csv"
    bad_log_path = bad_dir / "bad_rows_log.txt"

    counts = Counter()
    tran_ids = Counter()
    header = None

    working_encoding = detect_working_encoding(input_path, encoding, encoding_errors)

    with open_text(input_path, working_encoding, encoding_errors) as f, \
         bad_rows_path.open("w", encoding="utf-8", newline="") as bad_csv_file, \
         bad_log_path.open("w", encoding="utf-8", newline="") as bad_log_file:

        reader = csv.reader(f, delimiter=delimiter, quotechar=quotechar)
        bad_writer = csv.writer(bad_csv_file)

        try:
            header = next(reader)
            counts["header_rows"] += 1
        except StopIteration:
            raise ValueError("Input file is empty.")

        if header != expected_headers:
            counts["header_mismatch"] += 1
            bad_log_file.write("HEADER MISMATCH\n")
            bad_log_file.write(f"Expected: {expected_headers}\n")
            bad_log_file.write(f"Actual:   {header}\n")

        expected_col_count = len(expected_headers)
        bad_writer.writerow(["source_line_number", "reason", *expected_headers])

        for physical_line_num, row in enumerate(reader, start=2):
            counts["data_rows_read"] += 1

            if len(row) != expected_col_count:
                counts["bad_column_count"] += 1
                padded = row + [""] * max(0, expected_col_count - len(row))
                bad_writer.writerow([physical_line_num, f"expected {expected_col_count} columns, found {len(row)}", *padded[:expected_col_count]])
                bad_log_file.write(f"Line {physical_line_num}: expected {expected_col_count} columns, found {len(row)}\n")
                continue

            tran_id = blank_to_none(row[0])
            if not tran_id:
                counts["missing_tran_id"] += 1
                bad_writer.writerow([physical_line_num, "missing TRAN_ID", *row])
                bad_log_file.write(f"Line {physical_line_num}: missing TRAN_ID\n")
                continue

            tran_ids[tran_id] += 1
            counts["valid_rows"] += 1

    duplicate_tran_ids = {k: v for k, v in tran_ids.items() if v > 1}
    counts["duplicate_tran_id_count"] = len(duplicate_tran_ids)
    counts["duplicate_tran_id_rows"] = sum(v for v in duplicate_tran_ids.values())

    report = {
        "input_file": str(input_path),
        "encoding_used": working_encoding,
        "encoding_errors": encoding_errors,
        "bad_rows_csv": str(bad_rows_path),
        "bad_rows_log": str(bad_log_path),
        "header_matches_expected": header == expected_headers,
        "expected_column_count": len(expected_headers),
        "counts": dict(counts),
        "duplicate_tran_ids_sample": dict(list(duplicate_tran_ids.items())[:25]),
    }

    return report


def connect_db(db_path: Path, replace: bool) -> sqlite3.Connection:
    if db_path.exists() and replace:
        db_path.unlink()
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA temp_store=MEMORY;")
    conn.execute("PRAGMA cache_size=-200000;")
    return conn


def create_raw_table(conn: sqlite3.Connection):
    cols = ["source_line_number INTEGER NOT NULL"] + [f'"{h}" TEXT' for h in EXPECTED_HEADERS]
    conn.execute(f'DROP TABLE IF EXISTS "{RAW_TABLE}";')
    conn.execute(f'CREATE TABLE "{RAW_TABLE}" ({", ".join(cols)});')


def insert_raw_rows(
    conn: sqlite3.Connection,
    input_path: Path,
    bad_dir: Path,
    encoding: str,
    delimiter: str,
    quotechar: str,
    batch_size: int,
    encoding_errors: str = "strict",
) -> Dict:
    bad_dir.mkdir(parents=True, exist_ok=True)
    bad_rows_path = bad_dir / "bad_rows_import.csv"
    bad_log_path = bad_dir / "bad_rows_import_log.txt"

    counts = Counter()
    placeholders = ",".join(["?"] * (len(EXPECTED_HEADERS) + 1))
    col_names = ['"source_line_number"'] + [f'"{h}"' for h in EXPECTED_HEADERS]
    insert_sql = f'INSERT INTO "{RAW_TABLE}" ({",".join(col_names)}) VALUES ({placeholders})'

    batch = []

    working_encoding = detect_working_encoding(input_path, encoding, encoding_errors)

    with open_text(input_path, working_encoding, encoding_errors) as f, \
         bad_rows_path.open("w", encoding="utf-8", newline="") as bad_csv_file, \
         bad_log_path.open("w", encoding="utf-8", newline="") as bad_log_file:

        reader = csv.reader(f, delimiter=delimiter, quotechar=quotechar)
        bad_writer = csv.writer(bad_csv_file)
        bad_writer.writerow(["source_line_number", "reason", *EXPECTED_HEADERS])

        header = next(reader)
        if header != EXPECTED_HEADERS:
            raise ValueError("Header mismatch. Run --scan-only first and inspect bad_rows_log.txt.")

        for physical_line_num, row in enumerate(reader, start=2):
            counts["data_rows_read"] += 1

            if len(row) != len(EXPECTED_HEADERS):
                counts["rejected_rows"] += 1
                padded = row + [""] * max(0, len(EXPECTED_HEADERS) - len(row))
                bad_writer.writerow([physical_line_num, f"expected {len(EXPECTED_HEADERS)} columns, found {len(row)}", *padded[:len(EXPECTED_HEADERS)]])
                bad_log_file.write(f"Line {physical_line_num}: expected {len(EXPECTED_HEADERS)} columns, found {len(row)}\n")
                continue

            tran_id = blank_to_none(row[0])
            if not tran_id:
                counts["rejected_rows"] += 1
                bad_writer.writerow([physical_line_num, "missing TRAN_ID", *row])
                bad_log_file.write(f"Line {physical_line_num}: missing TRAN_ID\n")
                continue

            batch.append([physical_line_num, *row])
            if len(batch) >= batch_size:
                conn.executemany(insert_sql, batch)
                conn.commit()
                counts["inserted_rows"] += len(batch)
                batch.clear()

        if batch:
            conn.executemany(insert_sql, batch)
            conn.commit()
            counts["inserted_rows"] += len(batch)

    return {
        "encoding_used": working_encoding,
        "encoding_errors": encoding_errors,
        "counts": dict(counts),
        "bad_rows_import_csv": str(bad_rows_path),
        "bad_rows_import_log": str(bad_log_path),
    }


# ----------------------------
# Clean table, views, indexes
# ----------------------------

CLEAN_EXTRA_COLUMNS = [
    "tran_date_iso", "attest_date_iso", "review_date_iso", "due_date_iso",
    "occptn_ltr_date_iso", "filed_date_iso", "exp_date_iso",
    "amount_num", "aggregate_amount_num",
    "filer_norm", "contributor_payee_norm", "contributor_payee_name_norm",
    "emp_name_norm", "occupation_norm", "purpose_desc_norm",
    "address_full_norm", "city_norm", "state_norm", "zip5",
    "is_oregon", "is_out_of_state", "is_committee_transaction",
    "is_misc_transaction", "transaction_direction",
    "addr_house_number", "addr_predir", "addr_street_name", "addr_street_type",
    "addr_postdir", "addr_unit_type", "addr_unit_number",
    "addr_parse_confidence", "addr_parse_notes"
]


def create_clean_table(conn: sqlite3.Connection):
    conn.execute(f'DROP TABLE IF EXISTS "{CLEAN_TABLE}";')

    raw_cols = ["source_line_number INTEGER NOT NULL"] + [f'"{h}" TEXT' for h in EXPECTED_HEADERS]
    extra_cols = [
        '"tran_date_iso" TEXT',
        '"attest_date_iso" TEXT',
        '"review_date_iso" TEXT',
        '"due_date_iso" TEXT',
        '"occptn_ltr_date_iso" TEXT',
        '"filed_date_iso" TEXT',
        '"exp_date_iso" TEXT',
        '"amount_num" REAL',
        '"aggregate_amount_num" REAL',
        '"filer_norm" TEXT',
        '"contributor_payee_norm" TEXT',
        '"contributor_payee_name_norm" TEXT',
        '"emp_name_norm" TEXT',
        '"occupation_norm" TEXT',
        '"purpose_desc_norm" TEXT',
        '"address_full_norm" TEXT',
        '"city_norm" TEXT',
        '"state_norm" TEXT',
        '"zip5" TEXT',
        '"is_oregon" INTEGER',
        '"is_out_of_state" INTEGER',
        '"is_committee_transaction" INTEGER',
        '"is_misc_transaction" INTEGER',
        '"transaction_direction" TEXT',
        '"addr_house_number" TEXT',
        '"addr_predir" TEXT',
        '"addr_street_name" TEXT',
        '"addr_street_type" TEXT',
        '"addr_postdir" TEXT',
        '"addr_unit_type" TEXT',
        '"addr_unit_number" TEXT',
        '"addr_parse_confidence" TEXT',
        '"addr_parse_notes" TEXT',
    ]
    conn.execute(f'CREATE TABLE "{CLEAN_TABLE}" ({", ".join(raw_cols + extra_cols)});')


def transaction_direction(subtype: Optional[str]) -> Optional[str]:
    s = normalize_text(subtype)
    if not s:
        return None
    if "contribution" in s or "receipt" in s or "items sold" in s:
        return "money_in"
    if "expenditure" in s or "disbursement" in s:
        return "money_out"
    if "balance adjustment" in s:
        return "adjustment"
    return "other"


def build_clean_rows(conn: sqlite3.Connection, batch_size: int) -> Dict:
    counts = Counter()

    raw_select_cols = ["source_line_number"] + [f'"{h}"' for h in EXPECTED_HEADERS]
    cur = conn.execute(f'SELECT {",".join(raw_select_cols)} FROM "{RAW_TABLE}"')

    insert_cols = ["source_line_number"] + EXPECTED_HEADERS + CLEAN_EXTRA_COLUMNS
    placeholders = ",".join(["?"] * len(insert_cols))
    quoted_cols = ",".join([f'"{c}"' for c in insert_cols])
    insert_sql = f'INSERT INTO "{CLEAN_TABLE}" ({quoted_cols}) VALUES ({placeholders})'

    batch = []
    for row in cur:
        counts["raw_rows_read"] += 1
        source_line_number = row[0]
        values = list(row[1:])
        d = dict(zip(EXPECTED_HEADERS, values))

        state = normalize_state(d.get("STATE"))
        book_type = normalize_text(d.get("BOOK_TYPE"))
        contributor = d.get("CONTRIBUTOR_PAYEE")
        subtype = d.get("SUBTYPE")
        addr = parse_address(d.get("ADDR_LINE1"), d.get("ADDR_LINE2"))

        extra = {
            "tran_date_iso": parse_date_iso(d.get("TRAN_DATE"), date_only=True),
            "attest_date_iso": parse_date_iso(d.get("ATTEST_DATE")),
            "review_date_iso": parse_date_iso(d.get("REVIEW_DATE")),
            "due_date_iso": parse_date_iso(d.get("DUE_DATE")),
            "occptn_ltr_date_iso": parse_date_iso(d.get("OCCPTN_LTR_DATE"), date_only=True),
            "filed_date_iso": parse_date_iso(d.get("FILED_DATE")),
            "exp_date_iso": parse_date_iso(d.get("EXP_DATE"), date_only=True),
            "amount_num": parse_decimal(d.get("AMOUNT")),
            "aggregate_amount_num": parse_decimal(d.get("AGGREGATE_AMOUNT")),
            "filer_norm": normalize_name(d.get("FILER")),
            "contributor_payee_norm": normalize_text(contributor),
            "contributor_payee_name_norm": normalize_name(contributor),
            "emp_name_norm": normalize_text(d.get("EMP_NAME")),
            "occupation_norm": normalize_text(d.get("OCCPTN_TXT")),
            "purpose_desc_norm": normalize_text(d.get("PURP_DESC")),
            "address_full_norm": normalize_address_full(d.get("ADDR_LINE1"), d.get("ADDR_LINE2")),
            "city_norm": normalize_text(d.get("CITY")),
            "state_norm": state,
            "zip5": zip5(d.get("ZIP")),
            "is_oregon": 1 if state == "OR" else 0 if state else None,
            "is_out_of_state": 1 if state and state != "OR" else 0 if state else None,
            "is_committee_transaction": 1 if d.get("CONTRIBUTOR_PAYEE_COMMITTEE_ID") or (book_type and "committee" in book_type) else 0,
            "is_misc_transaction": 1 if (normalize_text(contributor) or "").startswith("miscellaneous") else 0,
            "transaction_direction": transaction_direction(subtype),
            **addr,
        }

        batch.append([source_line_number, *values, *[extra[c] for c in CLEAN_EXTRA_COLUMNS]])

        if len(batch) >= batch_size:
            conn.executemany(insert_sql, batch)
            conn.commit()
            counts["clean_rows_inserted"] += len(batch)
            batch.clear()

    if batch:
        conn.executemany(insert_sql, batch)
        conn.commit()
        counts["clean_rows_inserted"] += len(batch)

    return dict(counts)


def create_helper_tables(conn: sqlite3.Connection):
    conn.executescript("""
    DROP TABLE IF EXISTS filers;
    CREATE TABLE filers AS
    SELECT
        FILER_ID AS filer_id,
        FILER AS filer,
        filer_norm,
        COUNT(*) AS transaction_count,
        MIN(tran_date_iso) AS first_tran_date,
        MAX(tran_date_iso) AS last_tran_date,
        SUM(CASE WHEN transaction_direction = 'money_in' THEN amount_num ELSE 0 END) AS total_money_in,
        SUM(CASE WHEN transaction_direction = 'money_out' THEN amount_num ELSE 0 END) AS total_money_out
    FROM transactions
    WHERE FILER_ID IS NOT NULL AND FILER_ID <> ''
    GROUP BY FILER_ID, FILER, filer_norm;

    DROP TABLE IF EXISTS entities;
    CREATE TABLE entities AS
    SELECT
        contributor_payee_name_norm AS entity_name_norm,
        contributor_payee_norm AS entity_text_norm,
        CONTRIBUTOR_PAYEE AS contributor_payee,
        BOOK_TYPE AS book_type,
        EMP_NAME AS emp_name,
        emp_name_norm,
        OCCPTN_TXT AS occupation,
        occupation_norm,
        address_full_norm,
        addr_house_number,
        addr_predir,
        addr_street_name,
        addr_street_type,
        addr_postdir,
        addr_unit_type,
        addr_unit_number,
        city_norm,
        state_norm,
        zip5,
        COUNT(*) AS transaction_count,
        MIN(tran_date_iso) AS first_tran_date,
        MAX(tran_date_iso) AS last_tran_date,
        SUM(amount_num) AS total_amount
    FROM transactions
    WHERE contributor_payee_norm IS NOT NULL
      AND is_misc_transaction = 0
    GROUP BY
        contributor_payee_name_norm, contributor_payee_norm, CONTRIBUTOR_PAYEE,
        BOOK_TYPE, EMP_NAME, emp_name_norm, OCCPTN_TXT, occupation_norm,
        address_full_norm, addr_house_number, addr_predir, addr_street_name,
        addr_street_type, addr_postdir, addr_unit_type, addr_unit_number,
        city_norm, state_norm, zip5;

    DROP TABLE IF EXISTS purpose_codes;
    CREATE TABLE purpose_codes (
        tran_id TEXT NOT NULL,
        purpose_code TEXT NOT NULL,
        purpose_code_norm TEXT
    );
    """)

    cur = conn.execute('SELECT TRAN_ID, PURPOSE_CODES FROM transactions WHERE PURPOSE_CODES IS NOT NULL AND PURPOSE_CODES <> ""')
    rows = []
    for tran_id, purpose_codes in cur:
        for code in purpose_codes.split(";"):
            code = code.strip()
            if code:
                rows.append((tran_id, code, normalize_text(code)))
    conn.executemany("INSERT INTO purpose_codes (tran_id, purpose_code, purpose_code_norm) VALUES (?, ?, ?)", rows)
    conn.commit()


def create_views(conn: sqlite3.Connection):
    conn.executescript("""
    DROP VIEW IF EXISTS v_contributions;
    CREATE VIEW v_contributions AS
    SELECT * FROM transactions
    WHERE transaction_direction = 'money_in';

    DROP VIEW IF EXISTS v_expenditures;
    CREATE VIEW v_expenditures AS
    SELECT * FROM transactions
    WHERE transaction_direction = 'money_out';

    DROP VIEW IF EXISTS v_committee_transfers;
    CREATE VIEW v_committee_transfers AS
    SELECT * FROM transactions
    WHERE is_committee_transaction = 1;

    DROP VIEW IF EXISTS v_out_of_state_transactions;
    CREATE VIEW v_out_of_state_transactions AS
    SELECT * FROM transactions
    WHERE is_out_of_state = 1;

    DROP VIEW IF EXISTS v_large_transactions;
    CREATE VIEW v_large_transactions AS
    SELECT * FROM transactions
    WHERE amount_num >= 10000;

    DROP VIEW IF EXISTS v_misc_transactions;
    CREATE VIEW v_misc_transactions AS
    SELECT * FROM transactions
    WHERE is_misc_transaction = 1;

    DROP VIEW IF EXISTS v_address_search;
    CREATE VIEW v_address_search AS
    SELECT
        TRAN_ID, ORIGINAL_ID, TRAN_DATE, tran_date_iso, TRAN_STATUS,
        FILER_ID, FILER, CONTRIBUTOR_PAYEE, SUBTYPE, AMOUNT, amount_num,
        ADDR_LINE1, ADDR_LINE2, CITY, STATE, ZIP, zip5,
        address_full_norm, addr_house_number, addr_predir, addr_street_name,
        addr_street_type, addr_postdir, addr_unit_type, addr_unit_number,
        addr_parse_confidence
    FROM transactions
    WHERE address_full_norm IS NOT NULL;

    DROP VIEW IF EXISTS v_amendment_chains;
    CREATE VIEW v_amendment_chains AS
    SELECT
        ORIGINAL_ID AS original_id,
        COUNT(*) AS row_count,
        SUM(CASE WHEN TRAN_STATUS = 'Amended' THEN 1 ELSE 0 END) AS amended_row_count,
        MIN(tran_date_iso) AS first_tran_date,
        MAX(tran_date_iso) AS last_tran_date
    FROM transactions
    GROUP BY ORIGINAL_ID;
    """)


def create_indexes(conn: sqlite3.Connection):
    conn.executescript("""
    CREATE INDEX IF NOT EXISTS idx_raw_tran_id ON transactions_raw(TRAN_ID);
    CREATE INDEX IF NOT EXISTS idx_raw_original_id ON transactions_raw(ORIGINAL_ID);

    CREATE INDEX IF NOT EXISTS idx_tran_id ON transactions(TRAN_ID);
    CREATE INDEX IF NOT EXISTS idx_original_id ON transactions(ORIGINAL_ID);
    CREATE INDEX IF NOT EXISTS idx_filer_id ON transactions(FILER_ID);
    CREATE INDEX IF NOT EXISTS idx_tran_date ON transactions(tran_date_iso);
    CREATE INDEX IF NOT EXISTS idx_subtype ON transactions(SUBTYPE);
    CREATE INDEX IF NOT EXISTS idx_amount ON transactions(amount_num);
    CREATE INDEX IF NOT EXISTS idx_filer_date_subtype_amount ON transactions(FILER_ID, tran_date_iso, SUBTYPE, amount_num);

    CREATE INDEX IF NOT EXISTS idx_contributor_norm ON transactions(contributor_payee_norm);
    CREATE INDEX IF NOT EXISTS idx_contributor_name_norm ON transactions(contributor_payee_name_norm);
    CREATE INDEX IF NOT EXISTS idx_emp_name_norm ON transactions(emp_name_norm);
    CREATE INDEX IF NOT EXISTS idx_occupation_norm ON transactions(occupation_norm);

    CREATE INDEX IF NOT EXISTS idx_state_zip ON transactions(state_norm, zip5);
    CREATE INDEX IF NOT EXISTS idx_zip5 ON transactions(zip5);
    CREATE INDEX IF NOT EXISTS idx_city_state ON transactions(city_norm, state_norm);

    CREATE INDEX IF NOT EXISTS idx_address_full_norm ON transactions(address_full_norm);
    CREATE INDEX IF NOT EXISTS idx_address_parts ON transactions(addr_house_number, addr_street_name, addr_street_type, zip5);
    CREATE INDEX IF NOT EXISTS idx_address_house_zip_city ON transactions(addr_house_number, zip5, city_norm);

    CREATE INDEX IF NOT EXISTS idx_direction ON transactions(transaction_direction);
    CREATE INDEX IF NOT EXISTS idx_committee_transaction ON transactions(is_committee_transaction);
    CREATE INDEX IF NOT EXISTS idx_out_of_state ON transactions(is_out_of_state);

    CREATE INDEX IF NOT EXISTS idx_filers_filer_id ON filers(filer_id);
    CREATE INDEX IF NOT EXISTS idx_filers_norm ON filers(filer_norm);

    CREATE INDEX IF NOT EXISTS idx_entities_name ON entities(entity_name_norm);
    CREATE INDEX IF NOT EXISTS idx_entities_addr ON entities(addr_house_number, addr_street_name, addr_street_type, zip5);
    CREATE INDEX IF NOT EXISTS idx_entities_state_zip ON entities(state_norm, zip5);

    CREATE INDEX IF NOT EXISTS idx_purpose_codes_tran_id ON purpose_codes(tran_id);
    CREATE INDEX IF NOT EXISTS idx_purpose_codes_norm ON purpose_codes(purpose_code_norm);
    """)


def write_qa_report(conn: sqlite3.Connection, output_path: Path, scan_report: Dict, import_report: Dict, clean_report: Dict):
    def scalar(sql: str):
        return conn.execute(sql).fetchone()[0]

    subtype_counts = conn.execute("""
        SELECT SUBTYPE, COUNT(*) AS cnt
        FROM transactions
        GROUP BY SUBTYPE
        ORDER BY cnt DESC
        LIMIT 25
    """).fetchall()

    book_type_counts = conn.execute("""
        SELECT BOOK_TYPE, COUNT(*) AS cnt
        FROM transactions
        GROUP BY BOOK_TYPE
        ORDER BY cnt DESC
        LIMIT 25
    """).fetchall()

    qa = {
        "scan_report": scan_report,
        "import_report": import_report,
        "clean_report": clean_report,
        "database_counts": {
            "transactions_raw": scalar("SELECT COUNT(*) FROM transactions_raw"),
            "transactions": scalar("SELECT COUNT(*) FROM transactions"),
            "filers": scalar("SELECT COUNT(*) FROM filers"),
            "entities": scalar("SELECT COUNT(*) FROM entities"),
            "purpose_codes": scalar("SELECT COUNT(*) FROM purpose_codes"),
            "amended_rows": scalar("SELECT COUNT(*) FROM transactions WHERE TRAN_STATUS = 'Amended'"),
            "misc_rows": scalar("SELECT COUNT(*) FROM transactions WHERE is_misc_transaction = 1"),
            "out_of_state_rows": scalar("SELECT COUNT(*) FROM transactions WHERE is_out_of_state = 1"),
            "rows_with_parsed_high_confidence_address": scalar("SELECT COUNT(*) FROM transactions WHERE addr_parse_confidence = 'high'"),
            "rows_with_parsed_medium_confidence_address": scalar("SELECT COUNT(*) FROM transactions WHERE addr_parse_confidence = 'medium'"),
            "rows_with_low_confidence_address": scalar("SELECT COUNT(*) FROM transactions WHERE addr_parse_confidence = 'low'"),
            "rows_with_po_box": scalar("SELECT COUNT(*) FROM transactions WHERE addr_parse_confidence = 'po_box'"),
        },
        "top_subtypes": subtype_counts,
        "top_book_types": book_type_counts,
    }

    output_path.write_text(json.dumps(qa, indent=2), encoding="utf-8")


def parse_args():
    parser = argparse.ArgumentParser(description="Build SQLite database from Oregon campaign finance TXT/CSV export.")
    parser.add_argument("--input", required=True, help="Input TXT/CSV file path.")
    parser.add_argument("--db", required=True, help="Output SQLite database path.")
    parser.add_argument("--bad-dir", default=None, help="Directory for rejected rows/logs. Defaults to <db folder>\\bad_rows.")
    parser.add_argument("--encoding", default="utf-8-sig", help="Input file encoding. Default: utf-8-sig. If this fails, the script auto-tries cp1252 and latin-1.")
    parser.add_argument("--encoding-errors", default="strict", choices=["strict", "replace", "ignore"], help="How to handle encoding errors. Default: strict. Use replace only if the file has a few bad characters you can tolerate.")
    parser.add_argument("--delimiter", default=",", help="CSV delimiter. Default: comma.")
    parser.add_argument("--quotechar", default='"', help='CSV quote character. Default: double quote.')
    parser.add_argument("--batch-size", type=int, default=50000, help="Rows per batch insert. Default: 50000.")
    parser.add_argument("--scan-only", action="store_true", help="Only scan the input and write bad-row logs. Do not create database.")
    parser.add_argument("--replace", action="store_true", help="Replace existing database if present.")
    return parser.parse_args()


def main():
    args = parse_args()

    input_path = Path(args.input)
    db_path = Path(args.db)
    bad_dir = Path(args.bad_dir) if args.bad_dir else db_path.parent / "bad_rows"

    if not input_path.exists():
        print(f"ERROR: Input file does not exist: {input_path}", file=sys.stderr)
        sys.exit(1)

    if db_path.exists() and not args.replace and not args.scan_only:
        print(f"ERROR: Database already exists: {db_path}")
        print("Use --replace to overwrite it, or choose a different --db path.", file=sys.stderr)
        sys.exit(1)

    print("Scanning input file...")
    scan_report = scan_csv(
        input_path=input_path,
        bad_dir=bad_dir,
        encoding=args.encoding,
        delimiter=args.delimiter,
        quotechar=args.quotechar,
        expected_headers=EXPECTED_HEADERS,
        encoding_errors=args.encoding_errors,
    )

    scan_report_path = bad_dir / "scan_report.json"
    scan_report_path.write_text(json.dumps(scan_report, indent=2), encoding="utf-8")

    print(f"Encoding used: {scan_report.get('encoding_used')}")
    print(json.dumps(scan_report["counts"], indent=2))
    print(f"Scan report written to: {scan_report_path}")

    if args.scan_only:
        print("Scan-only mode complete. No database was created.")
        return

    print("Creating database...")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect_db(db_path, replace=args.replace)

    try:
        print("Creating raw table...")
        create_raw_table(conn)

        print("Importing valid rows into raw table...")
        import_report = insert_raw_rows(
            conn=conn,
            input_path=input_path,
            bad_dir=bad_dir,
            encoding=args.encoding,
            delimiter=args.delimiter,
            quotechar=args.quotechar,
            batch_size=args.batch_size,
            encoding_errors=args.encoding_errors,
        )
        print(json.dumps(import_report["counts"], indent=2))

        print("Creating cleaned/enhanced transaction table...")
        create_clean_table(conn)

        print("Populating cleaned/enhanced transaction table...")
        clean_report = build_clean_rows(conn, batch_size=args.batch_size)
        print(json.dumps(clean_report, indent=2))

        print("Creating helper tables...")
        create_helper_tables(conn)

        print("Creating views...")
        create_views(conn)

        print("Creating indexes...")
        create_indexes(conn)

        print("Creating investigation data...")
        create_investigation_tables(conn)

        print("Running ANALYZE...")
        conn.execute("ANALYZE;")
        conn.commit()

        qa_report_path = db_path.with_suffix(".qa_report.json")
        print("Writing QA report...")
        write_qa_report(conn, qa_report_path, scan_report, import_report, clean_report)

        print("\nDONE")
        print(f"Database: {db_path}")
        print(f"QA report: {qa_report_path}")
        print(f"Bad row files/logs: {bad_dir}")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
