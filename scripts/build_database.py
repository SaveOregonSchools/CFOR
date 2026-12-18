#!/usr/bin/env python3
r"""
Build a SQLite database from Oregon campaign finance transaction TXT/CSV data.

Recommended validation run for a full database extract:
    python scripts\build_database.py --input "C:\path\Transactions" --db "data\oregon_cf_new.db" --scan-only

Full build:
    python scripts\build_database.py --input "C:\path\Transactions" --db "data\oregon_cf_new.db"

Useful options:
    --bad-dir "C:\path\bad_rows"
    --source-format auto
    --encoding auto
    --replace
    --batch-size 50000
"""

import argparse
import csv
import glob
import hashlib
import json
import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from cfor.investigation_schema import create_investigation_tables


csv.field_size_limit(100_000_000)


LEGACY_HEADERS = [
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

# Backward-compatible name used by older callers and documentation.
EXPECTED_HEADERS = LEGACY_HEADERS

DATABASE_EXPORT_HEADERS = [
    "TRAN_RSN", "FILER_RSN", "FILER_ID", "FILER_CMITEE_RSN", "TRAN_HIST_RSN",
    "FILER_TRAN_ID", "TRAN_RSN_ORIG", "TRAN_DATE", "EXP_DATE", "TRAN_AMT",
    "AGATE_AMT", "CESTAT_CD", "DESCR", "STAT_DESCR", "PROCSTAT_CD",
    "PROC_STATUS_DESCR", "TRANTYPE_CD", "TRANTYPE_DESCR", "SUBTYPE_CD",
    "NOTE_TXT", "ATTEST_BY_NAME", "ATTEST_DATE", "REVIEW_BY_NAME", "REVIEW_DATE",
    "PYMTMTHD_CD", "PAY_MTHD", "DUE_DATE", "EXAM_LTR_DATE", "EXAM_DUE_DATE",
    "AMEND_REVIEW_DATE", "OCCPTN_LTR_DATE", "PYMT_SCHED_TXT", "PURP_DESC",
    "INTRST_RATE_TXT", "CHECK_NBR", "TRAN_STSFD_IND", "FILED_BY_NAME", "FILED_DATE",
    "ADDRBOOK_AGENT_RSN", "SUBTYPE_DESCR", "PURP_LIST", "FILER_NAME",
    "CONT_PAYEE_NAME", "BOOKTYPE_CD", "BOOK_TYPE", "CONT_CMITEE_RSN",
    "CONT_CMITEE_ID", "TITLE_TXT", "OCCPTN_TXT", "EMP_NAME", "EMP_CITY_TXT",
    "EMP_STATE_TXT", "EMPLOY_IND", "SELF_EMPLOY_IND", "FILER_BOOK_ID", "ADDRBOOK_RSN",
    "ORIG_BOOK_RSN", "AGENT_IND", "PURP_IND", "EXPEND_IND", "COSGNR_IND", "DESC_IND",
    "ASSOC_TRAN_IND", "ASSOC_SUBTYPE_CD", "AGATE_IND", "NONDSCLSR_RSN", "ADDR_LINE_1",
    "ADDR_LINE_2", "CITY_TXT", "ST_TXT", "ZIP_CODE", "ZIP_PLUS_FOUR", "CNTY_TXT",
    "CNTRY_DESCR", "EMAIL_ADDR", "FGN_POST_CODE_TXT", "CONT_PAYEE_DISP_NAME",
    "ADDRBOOK_AGENT_NAME", "UPDATE_DATE", "ADDRBOOK_EXPEND_NAME", "ADDRBOOK_EXPEND_RSN",
    "INKIND_IND", "FILERTYPE_CD", "FILERTYPE_DESCR",
]

DATABASE_TO_LEGACY = {
    "TRAN_ID": "TRAN_RSN", "ORIGINAL_ID": "TRAN_RSN_ORIG",
    "TRAN_DATE": "TRAN_DATE", "TRAN_STATUS": "STAT_DESCR",
    "FILER_ID": "FILER_ID", "FILER": "FILER_NAME",
    "CONTRIBUTOR_PAYEE": "CONT_PAYEE_NAME", "SUBTYPE": "SUBTYPE_DESCR",
    "AMOUNT": "TRAN_AMT", "AGGREGATE_AMOUNT": "AGATE_AMT",
    "CONTRIBUTOR_PAYEE_COMMITTEE_ID": "CONT_CMITEE_ID",
    "ATTEST_BY_NAME": "ATTEST_BY_NAME", "ATTEST_DATE": "ATTEST_DATE",
    "REVIEW_BY_NAME": "REVIEW_BY_NAME", "REVIEW_DATE": "REVIEW_DATE",
    "DUE_DATE": "DUE_DATE", "OCCPTN_LTR_DATE": "OCCPTN_LTR_DATE",
    "PYMT_SCHED_TXT": "PYMT_SCHED_TXT", "PURP_DESC": "PURP_DESC",
    "INTRST_RATE": "INTRST_RATE_TXT", "CHECK_NBR": "CHECK_NBR",
    "TRAN_STSFD_IND": "TRAN_STSFD_IND", "FILED_BY_NAME": "FILED_BY_NAME",
    "FILED_DATE": "FILED_DATE", "ADDRBOOK_AGENT_NAME": "ADDRBOOK_AGENT_NAME",
    "BOOK_TYPE": "BOOK_TYPE", "TITLE_TXT": "TITLE_TXT",
    "OCCPTN_TXT": "OCCPTN_TXT", "EMP_NAME": "EMP_NAME",
    "EMP_CITY": "EMP_CITY_TXT", "EMP_STATE": "EMP_STATE_TXT",
    # The public export labels EMPLOY_IND as NOT_EMPLOYED. Preserve that
    # historical CFOR alias while retaining EMPLOY_IND separately.
    "NOT_EMPLOYED": "EMPLOY_IND", "SELF_EMPLOYED": "SELF_EMPLOY_IND",
    "ADDR_LINE1": "ADDR_LINE_1", "ADDR_LINE2": "ADDR_LINE_2",
    "CITY": "CITY_TXT", "STATE": "ST_TXT", "ZIP": "ZIP_CODE",
    "ZIP_PLUS_FOUR": "ZIP_PLUS_FOUR", "COUNTY": "CNTY_TXT",
    "PURPOSE_CODES": "PURP_LIST", "EXP_DATE": "EXP_DATE",
}

RAW_SOURCE_COLUMNS = list(LEGACY_HEADERS)
for _column in DATABASE_EXPORT_HEADERS:
    if _column not in RAW_SOURCE_COLUMNS:
        RAW_SOURCE_COLUMNS.append(_column)

RAW_PROVENANCE_COLUMNS = [
    "source_filename", "source_file_order", "source_record_number",
    "source_line_number", "source_line_end_number", "source_format",
    "source_encoding",
]


@dataclass(frozen=True)
class InputSpec:
    path: Path
    source_format: str
    headers: Tuple[str, ...]
    encoding: str
    delimiter: str
    quotechar: str


SOURCE_FORMAT_HEADERS = {
    "legacy": tuple(LEGACY_HEADERS),
    "database": tuple(DATABASE_EXPORT_HEADERS),
}

SOURCE_FORMAT_DEFAULTS = {
    "legacy": {"encoding": "auto", "quotechar": '"'},
    "database": {"encoding": "latin-1", "quotechar": "'"},
}

RAW_TABLE = "transactions_raw"
CLEAN_TABLE = "transactions_all"
DEFAULT_VIEW = "transactions"

SUPPLEMENTAL_SOURCE_TABLES = (
    "campaign_finance_penalties",
    "cfor_data_imports",
    "committee_statements",
    "committee_statement_people",
)
SUPPLEMENTAL_SOURCE_VIEWS = (
    "v_current_committee_statements",
    "v_committee_statement_history",
)


# ----------------------------
# Normalization helpers
# ----------------------------

def blank_to_none(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    value = value.strip()
    return value if value != "" else None


CP1252_CONTROL_MAP = {}
for _codepoint in range(0x80, 0xA0):
    try:
        CP1252_CONTROL_MAP[chr(_codepoint)] = bytes([_codepoint]).decode("cp1252")
    except UnicodeDecodeError:
        CP1252_CONTROL_MAP[chr(_codepoint)] = "\N{REPLACEMENT CHARACTER}"


def repair_windows_text(value: Optional[str]) -> Tuple[Optional[str], int, int]:
    """Repair Windows smart punctuation after byte-safe latin-1 decoding.

    The raw table always retains the original decoded characters.  Clean/display
    columns translate defined Windows-1252 punctuation and visibly mark undefined
    control bytes rather than dropping them.
    """
    if value is None:
        return None, 0, 0
    repaired = []
    replacements = 0
    undefined = 0
    for char in value:
        replacement = CP1252_CONTROL_MAP.get(char)
        if replacement is None:
            repaired.append(char)
            continue
        repaired.append(replacement)
        replacements += 1
        if replacement == "\N{REPLACEMENT CHARACTER}":
            undefined += 1
    return "".join(repaired), replacements, undefined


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


def parse_datetime(value: Optional[str]) -> Optional[datetime]:
    value = blank_to_none(value)
    if not value:
        return None

    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            pass

    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def parse_date_iso(value: Optional[str], date_only: bool = False) -> Optional[str]:
    dt = parse_datetime(value)
    if dt is None:
        return None
    source = blank_to_none(value) or ""
    is_date_only = not any(marker in source for marker in (":", "T"))
    return dt.date().isoformat() if date_only or is_date_only else dt.isoformat(sep=" ")


def is_implausible_transaction_date(value: Optional[str]) -> bool:
    dt = parse_datetime(value)
    return dt is not None and dt.year < 2000


@dataclass(frozen=True)
class DateCorrection:
    tran_id: str
    original_value: str
    original_iso: Optional[str]
    effective_iso: Optional[str]
    correction_applied: int
    method: str
    confidence: str
    note: str
    evidence_tran_id: Optional[str] = None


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
    """Choose an encoding from samples spread across a legacy export.

    Full database extracts use an explicit latin-1 profile so every source byte
    is reversible.  This auto-detector remains for older public exports.
    """
    if preferred_encoding and preferred_encoding != "auto":
        return preferred_encoding

    candidates = []
    for enc in ["utf-8-sig", "utf-8", "cp1252", "latin-1"]:
        if enc and enc not in candidates:
            candidates.append(enc)

    sample_size = 1024 * 1024
    file_size = path.stat().st_size
    offsets = sorted({0, max(0, file_size // 2 - sample_size // 2), max(0, file_size - sample_size)})
    samples = []
    with path.open("rb") as handle:
        for offset in offsets:
            handle.seek(offset)
            samples.append(handle.read(sample_size))

    for enc in candidates:
        try:
            for raw in samples:
                raw.decode(enc, errors=errors)
            return enc
        except UnicodeDecodeError:
            continue

    return "latin-1"


def expand_input_paths(values: Sequence[str]) -> List[Path]:
    paths: List[Path] = []
    seen = set()
    for raw_value in values:
        expanded = Path(raw_value).expanduser()
        matches: Iterable[Path]
        if any(char in raw_value for char in "*?["):
            matches = (Path(value) for value in glob.glob(raw_value))
        elif expanded.is_dir():
            matches = sorted([*expanded.glob("*.csv"), *expanded.glob("*.txt")])
        else:
            matches = [expanded]
        for match in matches:
            resolved = match.resolve()
            key = str(resolved).casefold()
            if key not in seen:
                seen.add(key)
                paths.append(resolved)
    return sorted(paths, key=lambda value: str(value).casefold())


def _read_header(path: Path, delimiter: str) -> List[str]:
    with path.open("r", encoding="latin-1", errors="strict", newline="") as handle:
        reader = csv.reader(handle, delimiter=delimiter, quotechar='"')
        try:
            return next(reader)
        except StopIteration as exc:
            raise ValueError(f"Input file is empty: {path}") from exc


def resolve_input_specs(
    paths: Sequence[Path],
    source_format: str,
    encoding: str,
    delimiter: str,
    quotechar: str,
    encoding_errors: str,
) -> List[InputSpec]:
    specs = []
    for path in paths:
        header = _read_header(path, delimiter)
        detected_format = None
        for name, expected in SOURCE_FORMAT_HEADERS.items():
            if tuple(header) == expected:
                detected_format = name
                break
        if detected_format is None:
            raise ValueError(
                f"Unrecognized header in {path}. Expected the 42-column legacy "
                "export or the 84-column database extract."
            )
        if source_format != "auto" and source_format != detected_format:
            raise ValueError(
                f"{path} is {detected_format!r}, not requested format {source_format!r}."
            )
        defaults = SOURCE_FORMAT_DEFAULTS[detected_format]
        selected_encoding = encoding
        if selected_encoding == "auto":
            selected_encoding = str(defaults["encoding"])
            if selected_encoding == "auto":
                selected_encoding = detect_working_encoding(path, "auto", encoding_errors)
        selected_quotechar = quotechar if quotechar != "auto" else str(defaults["quotechar"])
        if len(selected_quotechar) != 1:
            raise ValueError("Quote character must be exactly one character.")
        specs.append(
            InputSpec(
                path=path,
                source_format=detected_format,
                headers=tuple(header),
                encoding=selected_encoding,
                delimiter=delimiter,
                quotechar=selected_quotechar,
            )
        )
    return specs


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(8 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def mapped_raw_values(spec: InputSpec, row: Sequence[str]) -> Dict[str, str]:
    source = dict(zip(spec.headers, row))
    mapped = dict(source)
    if spec.source_format == "database":
        for legacy_name, database_name in DATABASE_TO_LEGACY.items():
            mapped[legacy_name] = source.get(database_name, "")
    return mapped


def _iter_source_rows(spec: InputSpec, encoding_errors: str):
    with open_text(spec.path, spec.encoding, encoding_errors) as handle:
        reader = csv.reader(
            handle,
            delimiter=spec.delimiter,
            quotechar=spec.quotechar,
            doublequote=True,
        )
        header = next(reader)
        if tuple(header) != spec.headers:
            raise ValueError(f"Header changed between validation and import: {spec.path}")
        record_number = 0
        while True:
            start_line = reader.line_num + 1
            try:
                row = next(reader)
            except StopIteration:
                break
            record_number += 1
            yield record_number, start_line, reader.line_num, row


def scan_csv_files(
    specs: Sequence[InputSpec],
    bad_dir: Path,
    encoding_errors: str = "strict",
) -> Dict:
    bad_dir.mkdir(parents=True, exist_ok=True)
    bad_rows_path = bad_dir / "bad_rows_scan.csv"
    bad_log_path = bad_dir / "bad_rows_scan.log"
    global_counts = Counter()
    seen_ids = set()
    duplicate_ids = set()
    duplicate_samples = []
    file_reports = []

    with bad_rows_path.open("w", encoding="utf-8", newline="") as bad_handle, \
         bad_log_path.open("w", encoding="utf-8") as log_handle:
        bad_writer = csv.writer(bad_handle)
        bad_writer.writerow([
            "source_filename", "source_record_number", "source_line_number",
            "source_line_end_number", "reason", "row_json",
        ])
        for file_order, spec in enumerate(specs, start=1):
            counts = Counter()
            min_id = None
            max_id = None
            first_id = None
            last_id = None
            for record_number, start_line, end_line, row in _iter_source_rows(spec, encoding_errors):
                counts["data_rows_read"] += 1
                global_counts["data_rows_read"] += 1
                if len(row) != len(spec.headers):
                    counts["bad_column_count"] += 1
                    global_counts["bad_column_count"] += 1
                    reason = f"expected {len(spec.headers)} columns, found {len(row)}"
                    bad_writer.writerow([spec.path.name, record_number, start_line, end_line, reason, json.dumps(row)])
                    log_handle.write(f"{spec.path.name}:{start_line}-{end_line}: {reason}\n")
                    continue
                values = mapped_raw_values(spec, row)
                tran_id = blank_to_none(values.get("TRAN_ID"))
                if not tran_id:
                    counts["missing_tran_id"] += 1
                    global_counts["missing_tran_id"] += 1
                    bad_writer.writerow([spec.path.name, record_number, start_line, end_line, "missing TRAN_ID", json.dumps(row)])
                    continue
                try:
                    numeric_id = int(tran_id)
                    min_id = numeric_id if min_id is None else min(min_id, numeric_id)
                    max_id = numeric_id if max_id is None else max(max_id, numeric_id)
                except ValueError:
                    counts["nonnumeric_tran_id"] += 1
                    global_counts["nonnumeric_tran_id"] += 1
                if first_id is None:
                    first_id = tran_id
                last_id = tran_id
                if tran_id in seen_ids:
                    counts["duplicate_tran_id_rows"] += 1
                    global_counts["duplicate_tran_id_rows"] += 1
                    duplicate_ids.add(tran_id)
                    if len(duplicate_samples) < 25:
                        duplicate_samples.append({"source_filename": spec.path.name, "tran_id": tran_id})
                seen_ids.add(tran_id)
                counts["valid_rows"] += 1
                global_counts["valid_rows"] += 1

            file_reports.append({
                "source_filename": spec.path.name,
                "source_path": str(spec.path),
                "source_file_order": file_order,
                "source_format": spec.source_format,
                "encoding": spec.encoding,
                "delimiter": spec.delimiter,
                "quotechar": spec.quotechar,
                "bytes": spec.path.stat().st_size,
                "sha256": sha256_file(spec.path),
                "header_count": len(spec.headers),
                "header_matches_expected": tuple(spec.headers) == SOURCE_FORMAT_HEADERS[spec.source_format],
                "first_tran_id": first_id,
                "last_tran_id": last_id,
                "min_numeric_tran_id": min_id,
                "max_numeric_tran_id": max_id,
                "counts": dict(counts),
            })

    global_counts["unique_tran_ids"] = len(seen_ids)
    global_counts["duplicate_tran_id_count"] = len(duplicate_ids)
    fatal_issues = []
    for field in ("bad_column_count", "missing_tran_id", "nonnumeric_tran_id", "duplicate_tran_id_count"):
        if global_counts[field]:
            fatal_issues.append(f"{field}={global_counts[field]}")
    return {
        "files": file_reports,
        "counts": dict(global_counts),
        "duplicate_tran_ids_sample": duplicate_samples,
        "bad_rows_csv": str(bad_rows_path),
        "bad_rows_log": str(bad_log_path),
        "fatal_issues": fatal_issues,
    }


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
    cols = [
        "source_record_id INTEGER PRIMARY KEY",
        '"source_filename" TEXT NOT NULL',
        '"source_file_order" INTEGER NOT NULL',
        '"source_record_number" INTEGER NOT NULL',
        '"source_line_number" INTEGER NOT NULL',
        '"source_line_end_number" INTEGER NOT NULL',
        '"source_format" TEXT NOT NULL',
        '"source_encoding" TEXT NOT NULL',
    ] + [f'"{header}" TEXT' for header in RAW_SOURCE_COLUMNS]
    conn.execute(f'DROP TABLE IF EXISTS "{RAW_TABLE}";')
    conn.execute(f'CREATE TABLE "{RAW_TABLE}" ({", ".join(cols)});')


def create_source_file_manifest(conn: sqlite3.Connection, scan_report: Dict) -> None:
    """Store the validated file manifest inside the database for provenance."""
    conn.executescript("""
    DROP TABLE IF EXISTS source_file_manifest;
    CREATE TABLE source_file_manifest (
        source_file_order INTEGER PRIMARY KEY,
        source_filename TEXT NOT NULL,
        source_path TEXT NOT NULL,
        source_format TEXT NOT NULL,
        source_encoding TEXT NOT NULL,
        delimiter TEXT NOT NULL,
        quotechar TEXT NOT NULL,
        source_bytes INTEGER NOT NULL,
        sha256 TEXT NOT NULL,
        header_count INTEGER NOT NULL,
        header_matches_expected INTEGER NOT NULL,
        data_rows_read INTEGER NOT NULL,
        valid_rows INTEGER NOT NULL,
        rejected_rows INTEGER NOT NULL
    );
    """)
    rows = []
    for file_report in scan_report.get("files", []):
        counts = file_report.get("counts", {})
        rows.append((
            file_report["source_file_order"],
            file_report["source_filename"],
            file_report["source_path"],
            file_report["source_format"],
            file_report["encoding"],
            file_report["delimiter"],
            file_report["quotechar"],
            file_report["bytes"],
            file_report["sha256"],
            file_report["header_count"],
            int(bool(file_report["header_matches_expected"])),
            counts.get("data_rows_read", 0),
            counts.get("valid_rows", 0),
            counts.get("bad_column_count", 0) + counts.get("missing_tran_id", 0),
        ))
    conn.executemany(
        """
        INSERT INTO source_file_manifest (
            source_file_order, source_filename, source_path, source_format,
            source_encoding, delimiter, quotechar, source_bytes, sha256,
            header_count, header_matches_expected, data_rows_read, valid_rows,
            rejected_rows
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    conn.commit()


def _quote_identifier(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def copy_supplemental_data(
    conn: sqlite3.Connection,
    source_db_path: Optional[Path],
) -> Dict:
    """Copy non-transaction source datasets from a prior CFOR database."""
    if source_db_path is None:
        return {"source_database": None, "tables": {}, "indexes": [], "views": [], "missing": []}
    source_db_path = source_db_path.expanduser().resolve()
    if not source_db_path.is_file():
        raise FileNotFoundError(f"Supplemental source database does not exist: {source_db_path}")

    report = {
        "source_database": str(source_db_path),
        "tables": {},
        "indexes": [],
        "views": [],
        "missing": [],
    }
    for view_name in reversed(SUPPLEMENTAL_SOURCE_VIEWS):
        conn.execute(f"DROP VIEW IF EXISTS {_quote_identifier(view_name)}")
    for table_name in reversed(SUPPLEMENTAL_SOURCE_TABLES):
        conn.execute(f"DROP TABLE IF EXISTS {_quote_identifier(table_name)}")
    conn.commit()
    conn.execute("ATTACH DATABASE ? AS supplemental", (str(source_db_path),))
    try:
        for table_name in SUPPLEMENTAL_SOURCE_TABLES:
            schema_row = conn.execute(
                "SELECT sql FROM supplemental.sqlite_master WHERE type = 'table' AND name = ?",
                (table_name,),
            ).fetchone()
            if schema_row is None or not schema_row[0]:
                report["missing"].append(table_name)
                continue
            conn.execute(schema_row[0])
            quoted = _quote_identifier(table_name)
            conn.execute(f"INSERT INTO main.{quoted} SELECT * FROM supplemental.{quoted}")
            report["tables"][table_name] = conn.execute(
                f"SELECT COUNT(*) FROM main.{quoted}"
            ).fetchone()[0]

        for index_name, index_sql in conn.execute(
            """
            SELECT name, sql
            FROM supplemental.sqlite_master
            WHERE type = 'index' AND sql IS NOT NULL
              AND tbl_name IN (?, ?, ?, ?)
            ORDER BY name
            """,
            SUPPLEMENTAL_SOURCE_TABLES,
        ):
            conn.execute(index_sql)
            report["indexes"].append(index_name)

        for view_name in SUPPLEMENTAL_SOURCE_VIEWS:
            schema_row = conn.execute(
                "SELECT sql FROM supplemental.sqlite_master WHERE type = 'view' AND name = ?",
                (view_name,),
            ).fetchone()
            if schema_row is None or not schema_row[0]:
                report["missing"].append(view_name)
                continue
            conn.execute(schema_row[0])
            report["views"].append(view_name)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute("DETACH DATABASE supplemental")
    return report


def insert_raw_rows(
    conn: sqlite3.Connection,
    specs: Sequence[InputSpec],
    bad_dir: Path,
    batch_size: int,
    encoding_errors: str = "strict",
) -> Dict:
    bad_dir.mkdir(parents=True, exist_ok=True)
    bad_rows_path = bad_dir / "bad_rows_import.csv"
    bad_log_path = bad_dir / "bad_rows_import_log.txt"

    counts = Counter()
    insert_columns = RAW_PROVENANCE_COLUMNS + RAW_SOURCE_COLUMNS
    placeholders = ",".join(["?"] * len(insert_columns))
    col_names = [f'"{name}"' for name in insert_columns]
    insert_sql = f'INSERT INTO "{RAW_TABLE}" ({",".join(col_names)}) VALUES ({placeholders})'
    batch = []
    per_file = {}

    with bad_rows_path.open("w", encoding="utf-8", newline="") as bad_csv_file, \
         bad_log_path.open("w", encoding="utf-8", newline="") as bad_log_file:
        bad_writer = csv.writer(bad_csv_file)
        bad_writer.writerow(["source_filename", "source_record_number", "reason", "row_json"])
        for file_order, spec in enumerate(specs, start=1):
            file_counts = Counter()
            for record_number, start_line, end_line, row in _iter_source_rows(spec, encoding_errors):
                counts["data_rows_read"] += 1
                file_counts["data_rows_read"] += 1
                if len(row) != len(spec.headers):
                    counts["rejected_rows"] += 1
                    file_counts["rejected_rows"] += 1
                    reason = f"expected {len(spec.headers)} columns, found {len(row)}"
                    bad_writer.writerow([spec.path.name, record_number, reason, json.dumps(row)])
                    bad_log_file.write(f"{spec.path.name}:{start_line}-{end_line}: {reason}\n")
                    continue
                values = mapped_raw_values(spec, row)
                if not blank_to_none(values.get("TRAN_ID")):
                    counts["rejected_rows"] += 1
                    file_counts["rejected_rows"] += 1
                    bad_writer.writerow([spec.path.name, record_number, "missing TRAN_ID", json.dumps(row)])
                    continue
                provenance = [
                    spec.path.name, file_order, record_number, start_line, end_line,
                    spec.source_format, spec.encoding,
                ]
                batch.append(provenance + [values.get(column, "") for column in RAW_SOURCE_COLUMNS])
                if len(batch) >= batch_size:
                    conn.executemany(insert_sql, batch)
                    conn.commit()
                    counts["inserted_rows"] += len(batch)
                    file_counts["inserted_rows"] += len(batch)
                    batch.clear()
            if batch:
                conn.executemany(insert_sql, batch)
                conn.commit()
                counts["inserted_rows"] += len(batch)
                file_counts["inserted_rows"] += len(batch)
                batch.clear()
            per_file[spec.path.name] = dict(file_counts)

    return {
        "encoding_errors": encoding_errors,
        "counts": dict(counts),
        "files": per_file,
        "bad_rows_import_csv": str(bad_rows_path),
        "bad_rows_import_log": str(bad_log_path),
    }


def create_raw_indexes(conn: sqlite3.Connection) -> None:
    conn.executescript("""
    CREATE INDEX IF NOT EXISTS idx_raw_tran_id ON transactions_raw(TRAN_ID);
    CREATE INDEX IF NOT EXISTS idx_raw_original_id ON transactions_raw(ORIGINAL_ID);
    CREATE INDEX IF NOT EXISTS idx_raw_history_id ON transactions_raw(TRAN_HIST_RSN);
    """)


def _reviewed_year_expansion(raw_value: str) -> Optional[date]:
    """Apply only unambiguous zero/century repairs observed in this extract."""
    dt = parse_datetime(raw_value)
    if dt is None or dt.year >= 2000:
        return None
    match = re.match(r"^\d{1,2}/\d{1,2}/(\d{4})$", raw_value.strip())
    if not match:
        return None
    year_text = match.group(1)
    corrected_year = None
    if year_text.startswith("000") and year_text[-1] in "456789":
        corrected_year = 2000 + int(year_text[-1])
    elif int(year_text) < 1000 and year_text[-2:] in {"06", "07", "08", "09"}:
        corrected_year = 2000 + int(year_text[-2:])
    if corrected_year is None:
        return None
    try:
        return date(corrected_year, dt.month, dt.day)
    except ValueError:
        return None


REVIEWED_TRANSACTION_DATE_OVERRIDES = {
    "346819": {
        "original_value": "6/4/0200",
        "effective_date": date(2008, 6, 4),
        "method": "reviewed_row_context",
        "confidence": "high",
        "evidence_tran_id": None,
        "note": (
            "Corrected 6/4/0200 to 2008-06-04 after review of the same row's "
            "2008-07-03 filing and attestation dates."
        ),
    },
    "542546": {
        "original_value": "1/14/0029",
        "effective_date": date(2009, 1, 14),
        "method": "reviewed_row_context",
        "confidence": "high",
        "evidence_tran_id": None,
        "note": (
            "Corrected 1/14/0029 to 2009-01-14 after review of the same row's "
            "2009-03-04 filing date and surrounding record chronology."
        ),
    },
    "554711": {
        "original_value": "1/1/1970",
        "effective_date": date(2009, 3, 30),
        "method": "reviewed_amendment_chain",
        "confidence": "high",
        "evidence_tran_id": "554730",
        "note": (
            "Corrected the epoch-like 1/1/1970 value to 2009-03-30. Amendment "
            "554730 in the same ORIGINAL_ID chain supplies that date and matches "
            "the filer, counterparty, and $1,500 amount."
        ),
    },
}


REVIEWED_OTHER_DATE_OVERRIDES = {
    ("104626", "OCCPTN_LTR_DATE"): {
        "original_value": "3/3/0007",
        "effective_iso": "2007-03-03",
        "evidence": "TRAN_DATE=2/12/2006; FILED_DATE=10/20/2007",
    },
    ("413521", "OCCPTN_LTR_DATE"): {
        "original_value": "9/24/0008",
        "effective_iso": "2008-09-24",
        "evidence": "audited TRAN_DATE=2008-09-24; FILED_DATE=9/23/2008",
    },
    ("510604", "OCCPTN_LTR_DATE"): {
        "original_value": "11/30/0008",
        "effective_iso": "2008-11-30",
        "evidence": "TRAN_DATE=11/24/2008; FILED_DATE=12/16/2008",
    },
    ("4910901", "OCCPTN_LTR_DATE"): {
        "original_value": "5/8/0224",
        "effective_iso": "2024-05-08",
        "evidence": "TRAN_DATE=5/7/2024; FILED_DATE=5/13/2024",
    },
    ("5547936", "OCCPTN_LTR_DATE"): {
        "original_value": "3/2/0202",
        "effective_iso": "2026-03-02",
        "evidence": "TRAN_DATE=2/19/2026; FILED_DATE=2/21/2026",
    },
    ("5553787", "OCCPTN_LTR_DATE"): {
        "original_value": "2/26/0026",
        "effective_iso": "2026-02-26",
        "evidence": "TRAN_DATE=2/25/2026; FILED_DATE=3/1/2026",
    },
}


def reviewed_other_date_override(
    tran_id: str,
    field_name: str,
    raw_value: Optional[str],
) -> Optional[Dict]:
    override = REVIEWED_OTHER_DATE_OVERRIDES.get((tran_id, field_name))
    if override is None or raw_value is None:
        return None
    return override if raw_value.strip() == override["original_value"] else None


def create_date_corrections(conn: sqlite3.Connection) -> Dict[str, DateCorrection]:
    conn.executescript("""
    DROP TABLE IF EXISTS transaction_date_corrections;
    CREATE TABLE transaction_date_corrections (
        source_record_id INTEGER PRIMARY KEY,
        tran_id TEXT NOT NULL,
        original_id TEXT,
        source_filename TEXT NOT NULL,
        source_line_number INTEGER NOT NULL,
        original_value TEXT,
        original_iso TEXT,
        effective_iso TEXT,
        correction_applied INTEGER NOT NULL,
        method TEXT NOT NULL,
        confidence TEXT NOT NULL,
        evidence_tran_id TEXT,
        note TEXT NOT NULL
    );

    DROP TABLE IF EXISTS transaction_date_field_issues;
    CREATE TABLE transaction_date_field_issues (
        date_issue_id INTEGER PRIMARY KEY,
        source_record_id INTEGER NOT NULL,
        tran_id TEXT,
        field_name TEXT NOT NULL,
        raw_value TEXT,
        parsed_iso TEXT,
        effective_iso TEXT,
        correction_applied INTEGER NOT NULL DEFAULT 0,
        method TEXT,
        confidence TEXT,
        evidence TEXT,
        issue_type TEXT NOT NULL,
        note TEXT NOT NULL
    );
    """)

    issue_rows = []
    target_original_ids = set()
    for row in conn.execute(
        """
        SELECT source_record_id, source_filename, source_line_number,
               TRAN_ID, ORIGINAL_ID, TRAN_DATE
        FROM transactions_raw
        WHERE TRAN_DATE IS NOT NULL AND TRIM(TRAN_DATE) <> ''
        """
    ):
        source_record_id, source_filename, source_line_number, tran_id, original_id, raw_value = row
        parsed = parse_datetime(raw_value)
        if parsed is None or parsed.year < 2000:
            issue_rows.append({
                "source_record_id": source_record_id,
                "source_filename": source_filename,
                "source_line_number": source_line_number,
                "tran_id": tran_id or "",
                "original_id": original_id or tran_id or "",
                "raw_value": raw_value,
                "parsed": parsed,
            })
            target_original_ids.add(original_id or tran_id or "")

    chain_rows = defaultdict(list)
    target_list = sorted(value for value in target_original_ids if value)
    for offset in range(0, len(target_list), 500):
        batch = target_list[offset:offset + 500]
        placeholders = ",".join("?" for _ in batch)
        for tran_id, original_id, raw_value in conn.execute(
            f"SELECT TRAN_ID, ORIGINAL_ID, TRAN_DATE FROM transactions_raw "
            f"WHERE ORIGINAL_ID IN ({placeholders})",
            batch,
        ):
            parsed = parse_datetime(raw_value)
            if parsed is not None and parsed.year >= 2000:
                chain_rows[original_id].append((tran_id, parsed.date()))

    corrections: Dict[str, DateCorrection] = {}
    inserts = []
    for issue in issue_rows:
        raw_value = issue["raw_value"]
        parsed = issue["parsed"]
        original_iso = parsed.date().isoformat() if parsed is not None else None
        corrected_date = None
        evidence_tran_id = None
        method = "unresolved"
        confidence = "unresolved"
        note = "Source transaction date could not be corrected without guessing."

        if parsed is not None:
            exact_chain_dates = {
                (tran_id, candidate)
                for tran_id, candidate in chain_rows.get(issue["original_id"], [])
                if candidate.month == parsed.month and candidate.day == parsed.day
            }
            unique_dates = {candidate for _, candidate in exact_chain_dates}
            if len(unique_dates) == 1:
                corrected_date = next(iter(unique_dates))
                evidence_tran_id = sorted(
                    tran_id for tran_id, candidate in exact_chain_dates
                    if candidate == corrected_date
                )[0]
                method = "amendment_chain_same_month_day"
                confidence = "high"
                note = (
                    "Another row in the same ORIGINAL_ID chain has the same month/day "
                    "and a plausible four-digit year."
                )
            else:
                corrected_date = _reviewed_year_expansion(raw_value)
                if corrected_date is not None:
                    method = "reviewed_year_expansion"
                    confidence = "high"
                    note = (
                        "Expanded an unambiguous zero-padded/transposed century year "
                        "observed in the Secretary of State extract."
                    )
                else:
                    reviewed_override = REVIEWED_TRANSACTION_DATE_OVERRIDES.get(issue["tran_id"])
                    if (
                        reviewed_override is not None
                        and raw_value.strip() == reviewed_override["original_value"]
                    ):
                        corrected_date = reviewed_override["effective_date"]
                        method = reviewed_override["method"]
                        confidence = reviewed_override["confidence"]
                        evidence_tran_id = reviewed_override["evidence_tran_id"]
                        note = reviewed_override["note"]

        effective_iso = corrected_date.isoformat() if corrected_date else original_iso
        applied = int(corrected_date is not None and effective_iso != original_iso)
        correction = DateCorrection(
            tran_id=issue["tran_id"],
            original_value=raw_value,
            original_iso=original_iso,
            effective_iso=effective_iso,
            correction_applied=applied,
            method=method,
            confidence=confidence,
            note=note,
            evidence_tran_id=evidence_tran_id,
        )
        corrections[issue["tran_id"]] = correction
        inserts.append((
            issue["source_record_id"], issue["tran_id"], issue["original_id"],
            issue["source_filename"], issue["source_line_number"], raw_value,
            original_iso, effective_iso, applied, method, confidence,
            evidence_tran_id, note,
        ))

    conn.executemany(
        """
        INSERT INTO transaction_date_corrections (
            source_record_id, tran_id, original_id, source_filename,
            source_line_number, original_value, original_iso, effective_iso,
            correction_applied, method, confidence, evidence_tran_id, note
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        inserts,
    )
    conn.commit()
    return corrections


# ----------------------------
# Clean table, views, indexes
# ----------------------------

CLEAN_PROVENANCE_COLUMNS = [
    "source_record_id", "source_filename", "source_file_order",
    "source_record_number", "source_line_number", "source_line_end_number",
    "source_format", "source_encoding",
]

PROMOTED_SOURCE_FIELDS = {
    "source_filer_rsn": "FILER_RSN",
    "source_filer_committee_rsn": "FILER_CMITEE_RSN",
    "source_status_code": "CESTAT_CD",
    "source_description": "DESCR",
    "source_process_status_code": "PROCSTAT_CD",
    "source_process_status": "PROC_STATUS_DESCR",
    "source_transaction_type_code": "TRANTYPE_CD",
    "source_transaction_type": "TRANTYPE_DESCR",
    "source_subtype_code": "SUBTYPE_CD",
    "source_note": "NOTE_TXT",
    "source_payment_method_code": "PYMTMTHD_CD",
    "source_payment_method": "PAY_MTHD",
    "source_transaction_history_id": "TRAN_HIST_RSN",
    "source_filer_transaction_id": "FILER_TRAN_ID",
    "source_addressbook_agent_rsn": "ADDRBOOK_AGENT_RSN",
    "source_book_type_code": "BOOKTYPE_CD",
    "source_contributor_committee_rsn": "CONT_CMITEE_RSN",
    "source_employed_ind": "EMPLOY_IND",
    "source_self_employed_ind": "SELF_EMPLOY_IND",
    "source_filer_book_id": "FILER_BOOK_ID",
    "source_addressbook_rsn": "ADDRBOOK_RSN",
    "source_original_book_rsn": "ORIG_BOOK_RSN",
    "source_agent_ind": "AGENT_IND",
    "source_purpose_ind": "PURP_IND",
    "source_expenditure_ind": "EXPEND_IND",
    "source_cosigner_ind": "COSGNR_IND",
    "source_description_ind": "DESC_IND",
    "source_associated_transaction_ind": "ASSOC_TRAN_IND",
    "source_associated_subtype_code": "ASSOC_SUBTYPE_CD",
    "source_aggregate_ind": "AGATE_IND",
    "source_nondisclosure_rsn": "NONDSCLSR_RSN",
    "source_inkind_ind": "INKIND_IND",
    "source_filer_type_code": "FILERTYPE_CD",
    "source_filer_type": "FILERTYPE_DESCR",
    "source_country": "CNTRY_DESCR",
    "source_email": "EMAIL_ADDR",
    "source_foreign_post_code": "FGN_POST_CODE_TXT",
    "source_contributor_payee_display_name": "CONT_PAYEE_DISP_NAME",
    "source_update_date": "UPDATE_DATE",
    "source_addressbook_expenditure_name": "ADDRBOOK_EXPEND_NAME",
    "source_addressbook_expenditure_rsn": "ADDRBOOK_EXPEND_RSN",
}

CLEAN_EXTRA_SCHEMA = [
    ("tran_date_source_iso", "TEXT"), ("tran_date_iso", "TEXT"),
    ("tran_date_was_corrected", "INTEGER"), ("tran_date_quality", "TEXT"),
    ("tran_date_correction_method", "TEXT"), ("tran_date_correction_confidence", "TEXT"),
    ("tran_date_correction_note", "TEXT"), ("attest_date_iso", "TEXT"),
    ("review_date_iso", "TEXT"), ("due_date_iso", "TEXT"),
    ("occptn_ltr_date_iso", "TEXT"), ("filed_date_iso", "TEXT"),
    ("exp_date_iso", "TEXT"), ("examination_letter_date_iso", "TEXT"),
    ("examination_due_date_iso", "TEXT"), ("amendment_review_date_iso", "TEXT"),
    ("source_update_date_iso", "TEXT"), ("amount_num", "REAL"),
    ("aggregate_amount_num", "REAL"), ("filer_norm", "TEXT"),
    ("contributor_payee_norm", "TEXT"), ("contributor_payee_name_norm", "TEXT"),
    ("emp_name_norm", "TEXT"), ("occupation_norm", "TEXT"),
    ("purpose_desc_norm", "TEXT"), ("address_full_norm", "TEXT"),
    ("city_norm", "TEXT"), ("state_norm", "TEXT"), ("zip5", "TEXT"),
    ("is_oregon", "INTEGER"), ("is_out_of_state", "INTEGER"),
    ("is_committee_transaction", "INTEGER"), ("is_misc_transaction", "INTEGER"),
    ("transaction_direction", "TEXT"), ("addr_house_number", "TEXT"),
    ("addr_predir", "TEXT"), ("addr_street_name", "TEXT"),
    ("addr_street_type", "TEXT"), ("addr_postdir", "TEXT"),
    ("addr_unit_type", "TEXT"), ("addr_unit_number", "TEXT"),
    ("addr_parse_confidence", "TEXT"), ("addr_parse_notes", "TEXT"),
    ("is_deleted", "INTEGER"), ("is_complete", "INTEGER"),
    ("is_default_visible", "INTEGER"), ("version_count", "INTEGER"),
    ("version_rank", "INTEGER"), ("is_current_version", "INTEGER"),
    ("is_superseded", "INTEGER"), ("is_active_current", "INTEGER"),
    ("chain_integrity_flags", "TEXT"), ("has_amount_issue", "INTEGER"),
    ("text_repair_count", "INTEGER"), ("text_undefined_byte_count", "INTEGER"),
    ("quality_flags", "TEXT"),
] + [(name, "TEXT") for name in PROMOTED_SOURCE_FIELDS]

CLEAN_EXTRA_COLUMNS = [name for name, _ in CLEAN_EXTRA_SCHEMA]

OTHER_DATE_FIELDS = {
    "ATTEST_DATE": False, "REVIEW_DATE": False, "DUE_DATE": False,
    "OCCPTN_LTR_DATE": True, "FILED_DATE": False, "EXP_DATE": True,
    "EXAM_LTR_DATE": False, "EXAM_DUE_DATE": False,
    "AMEND_REVIEW_DATE": False, "UPDATE_DATE": False,
}

OTHER_DATE_ISO_COLUMNS = {
    "ATTEST_DATE": "attest_date_iso",
    "REVIEW_DATE": "review_date_iso",
    "DUE_DATE": "due_date_iso",
    "OCCPTN_LTR_DATE": "occptn_ltr_date_iso",
    "FILED_DATE": "filed_date_iso",
    "EXP_DATE": "exp_date_iso",
    "EXAM_LTR_DATE": "examination_letter_date_iso",
    "EXAM_DUE_DATE": "examination_due_date_iso",
    "AMEND_REVIEW_DATE": "amendment_review_date_iso",
    "UPDATE_DATE": "source_update_date_iso",
}


def create_clean_table(conn: sqlite3.Connection):
    conn.execute(f'DROP TABLE IF EXISTS "{CLEAN_TABLE}";')
    provenance_cols = [
        '"source_record_id" INTEGER PRIMARY KEY', '"source_filename" TEXT NOT NULL',
        '"source_file_order" INTEGER NOT NULL', '"source_record_number" INTEGER NOT NULL',
        '"source_line_number" INTEGER NOT NULL', '"source_line_end_number" INTEGER NOT NULL',
        '"source_format" TEXT NOT NULL', '"source_encoding" TEXT NOT NULL',
    ]
    compatibility_cols = [f'"{header}" TEXT' for header in LEGACY_HEADERS]
    extra_cols = [f'"{name}" {column_type}' for name, column_type in CLEAN_EXTRA_SCHEMA]
    conn.execute(
        f'CREATE TABLE "{CLEAN_TABLE}" ({", ".join(provenance_cols + compatibility_cols + extra_cols)});'
    )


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


def build_clean_rows(
    conn: sqlite3.Connection,
    batch_size: int,
    corrections: Dict[str, DateCorrection],
) -> Dict:
    counts = Counter()
    source_fields = list(LEGACY_HEADERS)
    for source_name in PROMOTED_SOURCE_FIELDS.values():
        if source_name not in source_fields:
            source_fields.append(source_name)
    for source_name in OTHER_DATE_FIELDS:
        if source_name not in source_fields:
            source_fields.append(source_name)
    raw_select_cols = [f'"{name}"' for name in CLEAN_PROVENANCE_COLUMNS + source_fields]
    cur = conn.execute(f'SELECT {",".join(raw_select_cols)} FROM "{RAW_TABLE}"')
    insert_cols = CLEAN_PROVENANCE_COLUMNS + LEGACY_HEADERS + CLEAN_EXTRA_COLUMNS
    placeholders = ",".join(["?"] * len(insert_cols))
    quoted_cols = ",".join([f'"{c}"' for c in insert_cols])
    insert_sql = f'INSERT INTO "{CLEAN_TABLE}" ({quoted_cols}) VALUES ({placeholders})'
    batch = []
    date_issue_batch = []
    for row in cur:
        counts["raw_rows_read"] += 1
        provenance_values = list(row[:len(CLEAN_PROVENANCE_COLUMNS)])
        source_record_id = provenance_values[0]
        raw_values = dict(zip(source_fields, row[len(CLEAN_PROVENANCE_COLUMNS):]))
        d = {}
        text_repair_count = 0
        text_undefined_count = 0
        for name, value in raw_values.items():
            repaired, repaired_count, undefined_count = repair_windows_text(value)
            d[name] = repaired
            text_repair_count += repaired_count
            text_undefined_count += undefined_count
        if text_repair_count:
            counts["rows_with_text_repairs"] += 1
            counts["text_replacements"] += text_repair_count
        if text_undefined_count:
            counts["rows_with_undefined_bytes"] += 1
            counts["undefined_byte_replacements"] += text_undefined_count

        state = normalize_state(d.get("STATE"))
        book_type = normalize_text(d.get("BOOK_TYPE"))
        contributor = d.get("CONTRIBUTOR_PAYEE")
        subtype = d.get("SUBTYPE")
        addr = parse_address(d.get("ADDR_LINE1"), d.get("ADDR_LINE2"))
        tran_id = blank_to_none(d.get("TRAN_ID")) or ""
        correction = corrections.get(tran_id)
        source_date_iso = parse_date_iso(d.get("TRAN_DATE"), date_only=True)
        effective_date_iso = correction.effective_iso if correction else source_date_iso
        amount_num = parse_decimal(d.get("AMOUNT"))
        aggregate_amount_num = parse_decimal(d.get("AGGREGATE_AMOUNT"))
        process_status = blank_to_none(d.get("PROC_STATUS_DESCR"))
        if not process_status and provenance_values[6] == "legacy":
            process_status = "Complete"
        is_deleted = int((blank_to_none(d.get("TRAN_STATUS")) or "").casefold() == "deleted")
        is_complete = int((process_status or "").casefold() == "complete")
        is_default_visible = int(not is_deleted and is_complete)
        quality_flags = []
        if correction:
            quality_flags.append(
                "transaction_date_corrected" if correction.correction_applied
                else "transaction_date_unresolved"
            )
            counts[quality_flags[-1]] += 1
        has_amount_issue = 0
        if blank_to_none(d.get("AMOUNT")) and amount_num is None:
            quality_flags.append("amount_parse_error")
            has_amount_issue = 1
        elif amount_num is not None:
            if amount_num < 0:
                quality_flags.append("negative_amount")
                has_amount_issue = 1
            elif amount_num == 0:
                quality_flags.append("zero_amount")
                has_amount_issue = 1
            if abs(amount_num) >= 10_000_000:
                quality_flags.append("extreme_amount")
                has_amount_issue = 1
        if is_deleted:
            quality_flags.append("deleted")
        if not is_complete:
            quality_flags.append("non_complete")
        if text_repair_count:
            quality_flags.append("source_text_repaired")
        if text_undefined_count:
            quality_flags.append("undefined_source_byte")

        other_date_issue_count = 0
        other_date_correction_count = 0
        other_date_values = {}
        for field_name, date_only in OTHER_DATE_FIELDS.items():
            raw_date = blank_to_none(d.get(field_name))
            if not raw_date:
                other_date_values[field_name] = None
                continue
            parsed_date = parse_datetime(raw_date)
            parsed_iso = parse_date_iso(raw_date, date_only=date_only)
            effective_iso = parsed_iso
            issue_type = None
            if parsed_date is None:
                issue_type = "invalid_date"
            elif parsed_date.year < 2000:
                issue_type = "implausible_year"
            if issue_type:
                other_date_issue_count += 1
                override = reviewed_other_date_override(tran_id, field_name, raw_date)
                if override:
                    effective_iso = override["effective_iso"]
                    correction_applied = 1
                    method = "reviewed_row_context"
                    confidence = "high"
                    evidence = override["evidence"]
                    note = (
                        f"Corrected the normalized {field_name} value to {effective_iso} "
                        f"after row-context review ({evidence}). The raw source value is retained."
                    )
                    counts["other_date_fields_corrected"] += 1
                    other_date_correction_count += 1
                else:
                    correction_applied = 0
                    method = "unresolved"
                    confidence = "unresolved"
                    evidence = None
                    note = (
                        "Original source value retained; normalized value was not "
                        "corrected without sufficient evidence."
                    )
                date_issue_batch.append((
                    source_record_id, tran_id, field_name, raw_date,
                    parsed_iso, effective_iso, correction_applied, method,
                    confidence, evidence, issue_type, note,
                ))
            other_date_values[field_name] = effective_iso
        if other_date_issue_count:
            quality_flags.append("other_date_issue")
            counts["rows_with_other_date_issues"] += 1
        if other_date_correction_count:
            quality_flags.append("other_date_corrected")

        extra = {
            "tran_date_source_iso": source_date_iso,
            "tran_date_iso": effective_date_iso,
            "tran_date_was_corrected": correction.correction_applied if correction else 0,
            "tran_date_quality": (
                "corrected" if correction and correction.correction_applied
                else "implausible_unresolved" if correction
                else "source"
            ),
            "tran_date_correction_method": correction.method if correction else None,
            "tran_date_correction_confidence": correction.confidence if correction else None,
            "tran_date_correction_note": correction.note if correction else None,
            **{
                iso_column: other_date_values[field_name]
                for field_name, iso_column in OTHER_DATE_ISO_COLUMNS.items()
            },
            "amount_num": amount_num,
            "aggregate_amount_num": aggregate_amount_num,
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
            "is_deleted": is_deleted,
            "is_complete": is_complete,
            "is_default_visible": is_default_visible,
            "version_count": 1,
            "version_rank": 1,
            "is_current_version": 1,
            "is_superseded": 0,
            "is_active_current": int(not is_deleted),
            "chain_integrity_flags": None,
            "has_amount_issue": has_amount_issue,
            "text_repair_count": text_repair_count,
            "text_undefined_byte_count": text_undefined_count,
            "quality_flags": ";".join(quality_flags) if quality_flags else None,
            **addr,
        }
        for clean_name, source_name in PROMOTED_SOURCE_FIELDS.items():
            extra[clean_name] = process_status if clean_name == "source_process_status" else d.get(source_name)

        compatibility_values = [d.get(name) for name in LEGACY_HEADERS]
        batch.append(provenance_values + compatibility_values + [extra[c] for c in CLEAN_EXTRA_COLUMNS])

        if len(batch) >= batch_size:
            conn.executemany(insert_sql, batch)
            if date_issue_batch:
                conn.executemany(
                    """
                    INSERT INTO transaction_date_field_issues (
                        source_record_id, tran_id, field_name, raw_value,
                        parsed_iso, effective_iso, correction_applied, method,
                        confidence, evidence, issue_type, note
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    date_issue_batch,
                )
                date_issue_batch.clear()
            conn.commit()
            counts["clean_rows_inserted"] += len(batch)
            batch.clear()

    if batch:
        conn.executemany(insert_sql, batch)
        if date_issue_batch:
            conn.executemany(
                """
                INSERT INTO transaction_date_field_issues (
                    source_record_id, tran_id, field_name, raw_value,
                    parsed_iso, effective_iso, correction_applied, method,
                    confidence, evidence, issue_type, note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                date_issue_batch,
            )
        conn.commit()
        counts["clean_rows_inserted"] += len(batch)

    return dict(counts)


def ensure_other_date_audit_schema(conn: sqlite3.Connection) -> None:
    existing = {
        row[1] for row in conn.execute("PRAGMA table_info(transaction_date_field_issues)")
    }
    additions = {
        "effective_iso": "TEXT",
        "correction_applied": "INTEGER NOT NULL DEFAULT 0",
        "method": "TEXT",
        "confidence": "TEXT",
        "evidence": "TEXT",
    }
    for column_name, definition in additions.items():
        if column_name not in existing:
            conn.execute(
                f"ALTER TABLE transaction_date_field_issues "
                f"ADD COLUMN {_quote_identifier(column_name)} {definition}"
            )
    conn.commit()


def apply_reviewed_other_date_overrides(conn: sqlite3.Connection) -> Dict:
    """Apply exact reviewed overrides to normalized fields, never raw fields."""
    ensure_other_date_audit_schema(conn)
    applied = []
    skipped = []
    for (tran_id, field_name), override in REVIEWED_OTHER_DATE_OVERRIDES.items():
        iso_column = OTHER_DATE_ISO_COLUMNS[field_name]
        row = conn.execute(
            f"SELECT source_record_id, {_quote_identifier(field_name)} "
            "FROM transactions_all WHERE TRAN_ID = ?",
            (tran_id,),
        ).fetchone()
        if row is None:
            skipped.append({"tran_id": tran_id, "field_name": field_name, "reason": "not_present"})
            continue
        source_record_id, raw_value = row
        matched = reviewed_other_date_override(tran_id, field_name, raw_value)
        if matched is None:
            raise RuntimeError(
                f"Reviewed override raw-value mismatch for {tran_id} {field_name}: {raw_value!r}"
            )
        evidence = override["evidence"]
        note = (
            f"Corrected the normalized {field_name} value to {override['effective_iso']} "
            f"after row-context review ({evidence}). The raw source value is retained."
        )
        conn.execute(
            f"""
            UPDATE transactions_all
            SET {_quote_identifier(iso_column)} = ?,
                quality_flags = CASE
                    WHEN quality_flags IS NULL OR quality_flags = '' THEN 'other_date_issue;other_date_corrected'
                    WHEN INSTR(';' || quality_flags || ';', ';other_date_corrected;') > 0 THEN quality_flags
                    ELSE quality_flags || ';other_date_corrected'
                END
            WHERE source_record_id = ?
            """,
            (override["effective_iso"], source_record_id),
        )
        updated = conn.execute(
            """
            UPDATE transaction_date_field_issues
            SET effective_iso = ?, correction_applied = 1,
                method = 'reviewed_row_context', confidence = 'high',
                evidence = ?, note = ?
            WHERE source_record_id = ? AND field_name = ?
            """,
            (override["effective_iso"], evidence, note, source_record_id, field_name),
        )
        if updated.rowcount == 0:
            conn.execute(
                """
                INSERT INTO transaction_date_field_issues (
                    source_record_id, tran_id, field_name, raw_value, parsed_iso,
                    effective_iso, correction_applied, method, confidence,
                    evidence, issue_type, note
                ) VALUES (?, ?, ?, ?, ?, ?, 1, 'reviewed_row_context', 'high', ?,
                          'implausible_year', ?)
                """,
                (
                    source_record_id, tran_id, field_name, raw_value,
                    parse_date_iso(raw_value, date_only=OTHER_DATE_FIELDS[field_name]),
                    override["effective_iso"], evidence, note,
                ),
            )
        applied.append({
            "tran_id": tran_id,
            "field_name": field_name,
            "original_value": raw_value,
            "effective_iso": override["effective_iso"],
            "evidence": evidence,
        })
    conn.commit()
    return {"applied": applied, "skipped": skipped}


def derive_version_flags(conn: sqlite3.Connection) -> Dict[str, int]:
    conn.executescript("""
    CREATE INDEX IF NOT EXISTS idx_all_tran_id_pre ON transactions_all(TRAN_ID);
    CREATE INDEX IF NOT EXISTS idx_all_original_id_pre ON transactions_all(ORIGINAL_ID);
    CREATE INDEX IF NOT EXISTS idx_all_history_id_pre ON transactions_all(source_transaction_history_id);
    """)
    conn.executescript("""
    DROP TABLE IF EXISTS temp._cfor_child_ids;
    CREATE TEMP TABLE _cfor_child_ids (
        tran_id TEXT PRIMARY KEY
    ) WITHOUT ROWID;
    INSERT OR IGNORE INTO _cfor_child_ids (tran_id)
    SELECT NULLIF(TRIM(source_transaction_history_id), '')
    FROM transactions_all
    WHERE NULLIF(TRIM(source_transaction_history_id), '') IS NOT NULL;

    DROP TABLE IF EXISTS temp._cfor_version_ranked;
    CREATE TEMP TABLE _cfor_version_ranked (
        source_record_id INTEGER PRIMARY KEY,
        chain_count INTEGER NOT NULL,
        calculated_rank INTEGER NOT NULL,
        chain_integrity_flags TEXT
    ) WITHOUT ROWID;

    INSERT INTO _cfor_version_ranked (
        source_record_id, chain_count, calculated_rank, chain_integrity_flags
    )
    WITH base AS (
        SELECT
            t.source_record_id,
            COALESCE(NULLIF(TRIM(t.ORIGINAL_ID), ''), t.TRAN_ID) AS chain_id,
            CASE WHEN child.tran_id IS NULL THEN 1 ELSE 0 END AS is_leaf,
            CAST(t.TRAN_ID AS INTEGER) AS numeric_tran_id,
            COALESCE(t.source_update_date_iso, t.filed_date_iso, '') AS chronology_date,
            CASE
                WHEN NULLIF(TRIM(t.source_transaction_history_id), '') IS NOT NULL
                 AND parent.TRAN_ID IS NULL
                THEN 'orphan_history_reference'
                ELSE NULL
            END AS chain_integrity_flags
        FROM transactions_all AS t
        LEFT JOIN _cfor_child_ids AS child
          ON child.tran_id = t.TRAN_ID
        LEFT JOIN transactions_all AS parent
          ON parent.TRAN_ID = NULLIF(TRIM(t.source_transaction_history_id), '')
    ),
    ranked AS (
        SELECT
            source_record_id,
            COUNT(*) OVER (PARTITION BY chain_id) AS chain_count,
            ROW_NUMBER() OVER (
                PARTITION BY chain_id
                ORDER BY
                    is_leaf DESC,
                    numeric_tran_id DESC,
                    chronology_date DESC,
                    source_record_id DESC
            ) AS calculated_rank,
            chain_integrity_flags
        FROM base
    )
    SELECT source_record_id, chain_count, calculated_rank, chain_integrity_flags
    FROM ranked;

    UPDATE transactions_all AS t
    SET
        version_count = r.chain_count,
        version_rank = r.calculated_rank,
        is_current_version = CASE WHEN r.calculated_rank = 1 THEN 1 ELSE 0 END,
        is_superseded = CASE WHEN r.calculated_rank = 1 THEN 0 ELSE 1 END,
        is_active_current = CASE
            WHEN r.calculated_rank = 1 AND t.is_deleted = 0 THEN 1 ELSE 0
        END,
        is_default_visible = CASE
            WHEN r.calculated_rank = 1 AND t.is_deleted = 0 AND t.is_complete = 1 THEN 1
            ELSE 0
        END,
        chain_integrity_flags = r.chain_integrity_flags
    FROM _cfor_version_ranked AS r
    WHERE r.source_record_id = t.source_record_id;

    DROP TABLE temp._cfor_version_ranked;
    DROP TABLE temp._cfor_child_ids;
    """)
    conn.commit()
    counts = conn.execute("""
        SELECT
            SUM(CASE WHEN version_count > 1 THEN 1 ELSE 0 END),
            SUM(CASE WHEN is_current_version = 1 THEN 1 ELSE 0 END),
            SUM(CASE WHEN is_active_current = 1 THEN 1 ELSE 0 END),
            SUM(CASE WHEN is_current_version = 1 AND is_deleted = 1 THEN 1 ELSE 0 END),
            SUM(CASE WHEN chain_integrity_flags IS NOT NULL THEN 1 ELSE 0 END)
        FROM transactions_all
    """).fetchone()
    return dict(zip(
        (
            "multi_version_rows", "current_rows", "active_current_rows",
            "terminal_deleted_rows", "orphan_history_rows",
        ),
        counts,
    ))


def create_transaction_scope_views(conn: sqlite3.Connection) -> None:
    conn.executescript("""
    DROP VIEW IF EXISTS transactions;
    CREATE VIEW transactions AS
    SELECT * FROM transactions_all
    WHERE is_default_visible = 1;

    DROP VIEW IF EXISTS transactions_non_deleted;
    CREATE VIEW transactions_non_deleted AS
    SELECT * FROM transactions_all
    WHERE is_active_current = 1;

    DROP VIEW IF EXISTS v_transactions_current_all;
    CREATE VIEW v_transactions_current_all AS
    SELECT * FROM transactions_all
    WHERE is_current_version = 1;

    DROP VIEW IF EXISTS v_transactions_active;
    CREATE VIEW v_transactions_active AS
    SELECT * FROM transactions_all
    WHERE is_active_current = 1;

    DROP VIEW IF EXISTS v_transactions_analysis;
    CREATE VIEW v_transactions_analysis AS
    SELECT * FROM transactions_all
    WHERE is_active_current = 1 AND is_complete = 1;
    """)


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
    FROM v_transactions_analysis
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
    FROM v_transactions_analysis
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
        source_record_id INTEGER NOT NULL,
        tran_id TEXT NOT NULL,
        purpose_code TEXT NOT NULL,
        purpose_code_norm TEXT
    );
    """)

    cur = conn.execute('SELECT source_record_id, TRAN_ID, PURPOSE_CODES FROM transactions_all WHERE PURPOSE_CODES IS NOT NULL AND PURPOSE_CODES <> ""')
    rows = []
    for source_record_id, tran_id, purpose_codes in cur:
        for code in purpose_codes.split(";"):
            code = code.strip()
            if code:
                rows.append((source_record_id, tran_id, code, normalize_text(code)))
    conn.executemany("INSERT INTO purpose_codes (source_record_id, tran_id, purpose_code, purpose_code_norm) VALUES (?, ?, ?, ?)", rows)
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
    FROM transactions_all
    GROUP BY ORIGINAL_ID;
    """)


def create_indexes(conn: sqlite3.Connection):
    conn.executescript("""
    CREATE INDEX IF NOT EXISTS idx_raw_tran_id ON transactions_raw(TRAN_ID);
    CREATE INDEX IF NOT EXISTS idx_raw_original_id ON transactions_raw(ORIGINAL_ID);

    CREATE INDEX IF NOT EXISTS idx_tran_id ON transactions_all(TRAN_ID);
    CREATE INDEX IF NOT EXISTS idx_original_id ON transactions_all(ORIGINAL_ID);
    CREATE INDEX IF NOT EXISTS idx_filer_id ON transactions_all(FILER_ID);
    CREATE INDEX IF NOT EXISTS idx_tran_date ON transactions_all(tran_date_iso);
    CREATE INDEX IF NOT EXISTS idx_subtype ON transactions_all(SUBTYPE);
    CREATE INDEX IF NOT EXISTS idx_amount ON transactions_all(amount_num);
    CREATE INDEX IF NOT EXISTS idx_filer_date_subtype_amount ON transactions_all(FILER_ID, tran_date_iso, SUBTYPE, amount_num);

    CREATE INDEX IF NOT EXISTS idx_contributor_norm ON transactions_all(contributor_payee_norm);
    CREATE INDEX IF NOT EXISTS idx_contributor_name_norm ON transactions_all(contributor_payee_name_norm);
    CREATE INDEX IF NOT EXISTS idx_emp_name_norm ON transactions_all(emp_name_norm);
    CREATE INDEX IF NOT EXISTS idx_occupation_norm ON transactions_all(occupation_norm);

    CREATE INDEX IF NOT EXISTS idx_state_zip ON transactions_all(state_norm, zip5);
    CREATE INDEX IF NOT EXISTS idx_zip5 ON transactions_all(zip5);
    CREATE INDEX IF NOT EXISTS idx_city_state ON transactions_all(city_norm, state_norm);

    CREATE INDEX IF NOT EXISTS idx_address_full_norm ON transactions_all(address_full_norm);
    CREATE INDEX IF NOT EXISTS idx_address_parts ON transactions_all(addr_house_number, addr_street_name, addr_street_type, zip5);
    CREATE INDEX IF NOT EXISTS idx_address_house_zip_city ON transactions_all(addr_house_number, zip5, city_norm);

    CREATE INDEX IF NOT EXISTS idx_direction ON transactions_all(transaction_direction);
    CREATE INDEX IF NOT EXISTS idx_committee_transaction ON transactions_all(is_committee_transaction);
    CREATE INDEX IF NOT EXISTS idx_out_of_state ON transactions_all(is_out_of_state);
    CREATE INDEX IF NOT EXISTS idx_record_visibility ON transactions_all(is_default_visible, is_deleted, is_complete);
    CREATE INDEX IF NOT EXISTS idx_current_analysis ON transactions_all(is_active_current, is_complete, FILER_ID, tran_date_iso);
    CREATE INDEX IF NOT EXISTS idx_process_status ON transactions_all(source_process_status);

    CREATE INDEX IF NOT EXISTS idx_filers_filer_id ON filers(filer_id);
    CREATE INDEX IF NOT EXISTS idx_filers_norm ON filers(filer_norm);

    CREATE INDEX IF NOT EXISTS idx_entities_name ON entities(entity_name_norm);
    CREATE INDEX IF NOT EXISTS idx_entities_addr ON entities(addr_house_number, addr_street_name, addr_street_type, zip5);
    CREATE INDEX IF NOT EXISTS idx_entities_state_zip ON entities(state_norm, zip5);

    CREATE INDEX IF NOT EXISTS idx_purpose_codes_tran_id ON purpose_codes(tran_id);
    CREATE INDEX IF NOT EXISTS idx_purpose_codes_source_record ON purpose_codes(source_record_id);
    CREATE INDEX IF NOT EXISTS idx_purpose_codes_norm ON purpose_codes(purpose_code_norm);
    """)


def write_date_audit_reports(conn: sqlite3.Connection, output_dir: Path) -> Dict[str, str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    corrections_path = output_dir / "transaction_date_corrections.csv"
    issues_path = output_dir / "other_date_field_issues.csv"
    correction_columns = [
        "source_record_id", "tran_id", "original_id", "source_filename",
        "source_line_number", "original_value", "original_iso", "effective_iso",
        "correction_applied", "method", "confidence", "evidence_tran_id", "note",
    ]
    with corrections_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(correction_columns)
        writer.writerows(conn.execute(
            f"SELECT {','.join(correction_columns)} FROM transaction_date_corrections "
            "ORDER BY source_record_id"
        ))
    issue_columns = [
        "source_record_id", "tran_id", "field_name", "raw_value",
        "parsed_iso", "effective_iso", "correction_applied", "method",
        "confidence", "evidence", "issue_type", "note",
    ]
    with issues_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(issue_columns)
        writer.writerows(conn.execute(
            f"SELECT {','.join(issue_columns)} FROM transaction_date_field_issues "
            "ORDER BY source_record_id, field_name"
        ))
    return {"transaction_date_corrections": str(corrections_path), "other_date_issues": str(issues_path)}


def validate_database(
    conn: sqlite3.Connection,
    scan_report: Dict,
    supplemental_report: Optional[Dict] = None,
) -> Dict:
    expected_rows = int(scan_report.get("counts", {}).get("valid_rows", 0))
    raw_rows = conn.execute("SELECT COUNT(*) FROM transactions_raw").fetchone()[0]
    clean_rows = conn.execute("SELECT COUNT(*) FROM transactions_all").fetchone()[0]
    unique_ids = conn.execute("SELECT COUNT(DISTINCT TRAN_ID) FROM transactions_all").fetchone()[0]
    quick_check = conn.execute("PRAGMA quick_check").fetchone()[0]
    required_objects = {
        row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE name IN ("
            "'source_file_manifest','transactions_all','transactions','transactions_non_deleted',"
            "'v_transactions_current_all','v_transactions_active','v_transactions_analysis',"
            "'transaction_date_corrections','transaction_date_field_issues')"
        )
    }
    expected_objects = {
        "source_file_manifest", "transactions_all", "transactions", "transactions_non_deleted",
        "v_transactions_current_all", "v_transactions_active", "v_transactions_analysis",
        "transaction_date_corrections", "transaction_date_field_issues",
    }
    issues = list(scan_report.get("fatal_issues", []))
    if raw_rows != expected_rows:
        issues.append(f"raw row mismatch: expected {expected_rows}, found {raw_rows}")
    if clean_rows != expected_rows:
        issues.append(f"clean row mismatch: expected {expected_rows}, found {clean_rows}")
    if unique_ids != clean_rows:
        issues.append(f"clean TRAN_ID uniqueness mismatch: {unique_ids} unique of {clean_rows}")
    if quick_check != "ok":
        issues.append(f"SQLite quick_check returned {quick_check!r}")
    missing_objects = sorted(expected_objects - required_objects)
    if missing_objects:
        issues.append(f"missing database objects: {', '.join(missing_objects)}")
    for table_name, expected_count in (supplemental_report or {}).get("tables", {}).items():
        quoted = _quote_identifier(table_name)
        actual_count = conn.execute(f"SELECT COUNT(*) FROM {quoted}").fetchone()[0]
        if actual_count != expected_count:
            issues.append(
                f"supplemental table {table_name} row mismatch: "
                f"expected {expected_count}, found {actual_count}"
            )
    return {
        "passed": not issues,
        "issues": issues,
        "expected_rows": expected_rows,
        "raw_rows": raw_rows,
        "clean_rows": clean_rows,
        "unique_tran_ids": unique_ids,
        "quick_check": quick_check,
        "required_objects_present": sorted(required_objects),
    }


def write_qa_report(
    conn: sqlite3.Connection,
    output_path: Path,
    scan_report: Dict,
    import_report: Dict,
    clean_report: Dict,
    version_report: Dict,
    validation_report: Dict,
    audit_report_paths: Dict[str, str],
    supplemental_report: Optional[Dict] = None,
):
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
            "source_files": scalar("SELECT COUNT(*) FROM source_file_manifest"),
            "transactions_raw": scalar("SELECT COUNT(*) FROM transactions_raw"),
            "transactions_all": scalar("SELECT COUNT(*) FROM transactions_all"),
            "transactions_default": scalar("SELECT COUNT(*) FROM transactions"),
            "transactions_non_deleted": scalar("SELECT COUNT(*) FROM transactions_non_deleted"),
            "transactions_current_all": scalar("SELECT COUNT(*) FROM v_transactions_current_all"),
            "transactions_active_current": scalar("SELECT COUNT(*) FROM v_transactions_active"),
            "transactions_analysis": scalar("SELECT COUNT(*) FROM v_transactions_analysis"),
            "filers": scalar("SELECT COUNT(*) FROM filers"),
            "entities": scalar("SELECT COUNT(*) FROM entities"),
            "purpose_codes": scalar("SELECT COUNT(*) FROM purpose_codes"),
            "original_rows_all": scalar("SELECT COUNT(*) FROM transactions_all WHERE TRAN_STATUS = 'Original'"),
            "amended_rows_all": scalar("SELECT COUNT(*) FROM transactions_all WHERE TRAN_STATUS = 'Amended'"),
            "deleted_rows_all": scalar("SELECT COUNT(*) FROM transactions_all WHERE is_deleted = 1"),
            "non_complete_rows_all": scalar("SELECT COUNT(*) FROM transactions_all WHERE is_complete = 0"),
            "misc_rows": scalar("SELECT COUNT(*) FROM transactions WHERE is_misc_transaction = 1"),
            "out_of_state_rows": scalar("SELECT COUNT(*) FROM transactions WHERE is_out_of_state = 1"),
            "rows_with_parsed_high_confidence_address": scalar("SELECT COUNT(*) FROM transactions WHERE addr_parse_confidence = 'high'"),
            "rows_with_parsed_medium_confidence_address": scalar("SELECT COUNT(*) FROM transactions WHERE addr_parse_confidence = 'medium'"),
            "rows_with_low_confidence_address": scalar("SELECT COUNT(*) FROM transactions WHERE addr_parse_confidence = 'low'"),
            "rows_with_po_box": scalar("SELECT COUNT(*) FROM transactions WHERE addr_parse_confidence = 'po_box'"),
            "transaction_date_issues": scalar("SELECT COUNT(*) FROM transaction_date_corrections"),
            "transaction_dates_corrected": scalar("SELECT COUNT(*) FROM transaction_date_corrections WHERE correction_applied = 1"),
            "transaction_dates_unresolved": scalar("SELECT COUNT(*) FROM transaction_date_corrections WHERE correction_applied = 0"),
            "other_date_field_issues": scalar("SELECT COUNT(*) FROM transaction_date_field_issues"),
            "other_date_fields_corrected": scalar("SELECT COUNT(*) FROM transaction_date_field_issues WHERE correction_applied = 1"),
            "other_date_fields_unresolved": scalar("SELECT COUNT(*) FROM transaction_date_field_issues WHERE correction_applied = 0"),
            "negative_amount_rows": scalar("SELECT COUNT(*) FROM transactions_all WHERE amount_num < 0"),
            "zero_amount_rows": scalar("SELECT COUNT(*) FROM transactions_all WHERE amount_num = 0"),
            "extreme_amount_rows": scalar("SELECT COUNT(*) FROM transactions_all WHERE ABS(amount_num) >= 10000000"),
            "rows_with_text_repairs": scalar("SELECT COUNT(*) FROM transactions_all WHERE text_repair_count > 0"),
            "rows_with_undefined_source_bytes": scalar("SELECT COUNT(*) FROM transactions_all WHERE text_undefined_byte_count > 0"),
        },
        "lifecycle_processing_matrix": conn.execute(
            """
            SELECT TRAN_STATUS, source_process_status, COUNT(*)
            FROM transactions_all
            GROUP BY TRAN_STATUS, source_process_status
            ORDER BY TRAN_STATUS, source_process_status
            """
        ).fetchall(),
        "date_correction_methods": conn.execute(
            """
            SELECT method, confidence, correction_applied, COUNT(*)
            FROM transaction_date_corrections
            GROUP BY method, confidence, correction_applied
            ORDER BY method, confidence
            """
        ).fetchall(),
        "version_report": version_report,
        "validation": validation_report,
        "audit_reports": audit_report_paths,
        "supplemental_data": supplemental_report or {},
        "top_subtypes": subtype_counts,
        "top_book_types": book_type_counts,
    }

    output_path.write_text(json.dumps(qa, indent=2), encoding="utf-8")


def parse_args():
    parser = argparse.ArgumentParser(
        description=(
            "Build a validated SQLite database from one or more Oregon campaign "
            "finance transaction exports."
        )
    )
    parser.add_argument(
        "--input",
        required=True,
        nargs="+",
        help="One or more input files, directories, or glob patterns.",
    )
    parser.add_argument("--db", required=True, help="Output SQLite database path.")
    parser.add_argument(
        "--bad-dir",
        default=None,
        help="Directory for validation logs and audit CSVs. Defaults to <db stem>_qa.",
    )
    parser.add_argument(
        "--source-format",
        default="auto",
        choices=["auto", "legacy", "database"],
        help="Input layout. Default: detect from the exact header.",
    )
    parser.add_argument(
        "--encoding",
        default="auto",
        help="Input encoding. Default: format-aware auto detection (latin-1 for the full database extract).",
    )
    parser.add_argument("--encoding-errors", default="strict", choices=["strict", "replace", "ignore"], help="How to handle encoding errors. Default: strict. Use replace only if the file has a few bad characters you can tolerate.")
    parser.add_argument("--delimiter", default=",", help="CSV delimiter. Default: comma.")
    parser.add_argument(
        "--quotechar",
        default="auto",
        help="CSV quote character. Default: format-aware (apostrophe for the full database extract).",
    )
    parser.add_argument(
        "--supplemental-from",
        default=None,
        help=(
            "Prior CFOR database from which to preserve penalty and Statement "
            "of Organization source tables."
        ),
    )
    parser.add_argument("--batch-size", type=int, default=50000, help="Rows per batch insert. Default: 50000.")
    parser.add_argument("--scan-only", action="store_true", help="Only scan all inputs and write validation logs. Do not create a database.")
    parser.add_argument(
        "--resume-staged",
        action="store_true",
        help=(
            "Resume an existing <db>.building file after its raw and clean rows "
            "were fully committed and revalidated against the inputs."
        ),
    )
    parser.add_argument("--replace", action="store_true", help="Replace existing database if present.")
    return parser.parse_args()


def main():
    args = parse_args()
    db_path = Path(args.db)
    supplemental_source = Path(args.supplemental_from) if args.supplemental_from else None
    bad_dir = Path(args.bad_dir) if args.bad_dir else db_path.with_name(f"{db_path.stem}_qa")
    input_paths = expand_input_paths(args.input)
    invalid_paths = [path for path in input_paths if not path.is_file()]
    if not input_paths:
        print("ERROR: No input files matched --input.", file=sys.stderr)
        sys.exit(1)
    if invalid_paths:
        print(f"ERROR: Input is not a file: {invalid_paths[0]}", file=sys.stderr)
        sys.exit(1)
    if supplemental_source is not None and not supplemental_source.expanduser().is_file():
        print(
            f"ERROR: Supplemental source database does not exist: {supplemental_source}",
            file=sys.stderr,
        )
        sys.exit(1)

    try:
        specs = resolve_input_specs(
            paths=input_paths,
            source_format=args.source_format,
            encoding=args.encoding,
            delimiter=args.delimiter,
            quotechar=args.quotechar,
            encoding_errors=args.encoding_errors,
        )
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)

    if db_path.exists() and not args.replace and not args.scan_only:
        print(f"ERROR: Database already exists: {db_path}")
        print("Use --replace to overwrite it, or choose a different --db path.", file=sys.stderr)
        sys.exit(1)

    print(f"Scanning {len(specs)} input file(s)...")
    scan_report = scan_csv_files(
        specs=specs,
        bad_dir=bad_dir,
        encoding_errors=args.encoding_errors,
    )

    scan_report_path = bad_dir / "scan_report.json"
    scan_report_path.write_text(json.dumps(scan_report, indent=2), encoding="utf-8")

    for file_report in scan_report["files"]:
        print(
            f"  {file_report['source_filename']}: "
            f"{file_report['counts'].get('valid_rows', 0):,} rows, "
            f"{file_report['encoding']}, SHA-256 {file_report['sha256'][:12]}..."
        )
    print(json.dumps(scan_report["counts"], indent=2))
    print(f"Scan report written to: {scan_report_path}")

    if scan_report["fatal_issues"]:
        print("ERROR: Structural source-data validation failed:", file=sys.stderr)
        for issue in scan_report["fatal_issues"]:
            print(f"  - {issue}", file=sys.stderr)
        print("No database was created.", file=sys.stderr)
        sys.exit(2)

    if args.scan_only:
        print("Scan-only mode complete. No database was created.")
        return

    print("Opening staged database..." if args.resume_staged else "Creating staged database...")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    staging_path = db_path.with_name(f"{db_path.name}.building")
    if args.resume_staged:
        if not staging_path.is_file():
            print(f"ERROR: Staged database does not exist: {staging_path}", file=sys.stderr)
            sys.exit(1)
        conn = connect_db(staging_path, replace=False)
    else:
        if staging_path.exists():
            staging_path.unlink()
        conn = connect_db(staging_path, replace=True)
    build_succeeded = False

    try:
        if args.resume_staged:
            expected_rows = scan_report["counts"].get("valid_rows", 0)
            raw_rows = conn.execute("SELECT COUNT(*) FROM transactions_raw").fetchone()[0]
            clean_rows = conn.execute("SELECT COUNT(*) FROM transactions_all").fetchone()[0]
            manifest_rows = conn.execute("SELECT COUNT(*) FROM source_file_manifest").fetchone()[0]
            if raw_rows != expected_rows or clean_rows != expected_rows:
                raise RuntimeError(
                    "Staged database cannot be resumed: expected "
                    f"{expected_rows} rows, found raw={raw_rows}, clean={clean_rows}."
                )
            if manifest_rows != len(specs):
                raise RuntimeError(
                    "Staged database source manifest does not match the input file count."
                )
            correction_summary = conn.execute("""
                SELECT
                    SUM(CASE WHEN correction_applied = 1 THEN 1 ELSE 0 END),
                    SUM(CASE WHEN correction_applied = 0 THEN 1 ELSE 0 END)
                FROM transaction_date_corrections
            """).fetchone()
            clean_summary = conn.execute("""
                SELECT
                    SUM(CASE WHEN text_repair_count > 0 THEN 1 ELSE 0 END),
                    SUM(text_repair_count),
                    SUM(CASE WHEN text_undefined_byte_count > 0 THEN 1 ELSE 0 END),
                    SUM(text_undefined_byte_count)
                FROM transactions_all
            """).fetchone()
            import_report = {
                "resumed_from_staging": True,
                "counts": {"data_rows_read": raw_rows, "inserted_rows": raw_rows},
            }
            clean_report = {
                "resumed_from_staging": True,
                "raw_rows_read": raw_rows,
                "clean_rows_inserted": clean_rows,
                "transaction_date_corrected": correction_summary[0] or 0,
                "transaction_date_unresolved": correction_summary[1] or 0,
                "rows_with_other_date_issues": conn.execute(
                    "SELECT COUNT(DISTINCT source_record_id) FROM transaction_date_field_issues"
                ).fetchone()[0],
                "rows_with_text_repairs": clean_summary[0] or 0,
                "text_replacements": clean_summary[1] or 0,
                "rows_with_undefined_bytes": clean_summary[2] or 0,
                "undefined_byte_replacements": clean_summary[3] or 0,
            }
            print("Staged raw/clean/date data revalidated; resuming after clean import.")
            print(json.dumps(clean_report, indent=2))
        else:
            print("Creating raw table...")
            create_raw_table(conn)
            create_source_file_manifest(conn, scan_report)

            print("Importing valid rows into raw table...")
            import_report = insert_raw_rows(
                conn=conn,
                specs=specs,
                bad_dir=bad_dir,
                batch_size=args.batch_size,
                encoding_errors=args.encoding_errors,
            )
            print(json.dumps(import_report["counts"], indent=2))

            if import_report["counts"].get("inserted_rows", 0) != scan_report["counts"].get("valid_rows", 0):
                raise RuntimeError("Imported-row count does not match the validated scan count.")

            print("Indexing source identifiers...")
            create_raw_indexes(conn)

            print("Reviewing source transaction dates...")
            corrections = create_date_corrections(conn)
            correction_counts = conn.execute(
                "SELECT correction_applied, COUNT(*) FROM transaction_date_corrections GROUP BY correction_applied"
            ).fetchall()
            print(f"Date review rows: {len(corrections):,}; correction groups: {correction_counts}")

            print("Creating cleaned/enhanced transaction table...")
            create_clean_table(conn)

            print("Populating cleaned/enhanced transaction table...")
            clean_report = build_clean_rows(conn, batch_size=args.batch_size, corrections=corrections)
            print(json.dumps(clean_report, indent=2))

        print("Applying reviewed secondary-date decisions...")
        other_date_override_report = apply_reviewed_other_date_overrides(conn)
        clean_report["other_date_fields_corrected"] = len(other_date_override_report["applied"])
        clean_report["other_date_override_skipped"] = other_date_override_report["skipped"]
        print(json.dumps(other_date_override_report, indent=2))

        print("Resolving amendment/version chains...")
        version_report = derive_version_flags(conn)
        print(json.dumps(version_report, indent=2))

        print("Creating record-scope views...")
        create_transaction_scope_views(conn)

        print("Preserving supplemental source datasets...")
        supplemental_report = copy_supplemental_data(conn, supplemental_source)
        if supplemental_report["source_database"]:
            print(json.dumps(supplemental_report, indent=2))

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
        audit_report_paths = write_date_audit_reports(conn, bad_dir)
        print("Validating row counts and database integrity...")
        validation_report = validate_database(conn, scan_report, supplemental_report)
        print("Writing QA report...")
        write_qa_report(
            conn, qa_report_path, scan_report, import_report, clean_report,
            version_report, validation_report, audit_report_paths,
            supplemental_report,
        )
        if not validation_report["passed"]:
            raise RuntimeError(
                "Database validation failed: " + "; ".join(validation_report["issues"])
            )

        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn.execute("PRAGMA journal_mode=DELETE;")
        conn.commit()
        build_succeeded = True

    finally:
        conn.close()

    if build_succeeded:
        os.replace(staging_path, db_path)
        print("\nDONE")
        print(f"Database: {db_path}")
        print(f"QA report: {qa_report_path}")
        print(f"Validation and date-audit files: {bad_dir}")


if __name__ == "__main__":
    main()
