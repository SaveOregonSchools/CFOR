import os
import re
import sqlite3
from pathlib import Path
from typing import List

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")
DEFAULT_DB = PROJECT_ROOT / "data" / "oregon_cf.db"
DB_PATH = Path(os.getenv("OR_CF_DB_PATH", str(DEFAULT_DB))).expanduser()

TRANSACTION_RECORD_SCOPES = {
    "default": "transactions",
    "non_deleted": "transactions_non_deleted",
    "all": "transactions_all",
}


def current_db_path() -> str:
    return str(DB_PATH)


class ReadOnlyConnection(sqlite3.Connection):
    """CFOR's immutable, URI-enabled connection. See cash_ledger.prepare_ledger."""


def connect_ro() -> sqlite3.Connection:
    # Open read-only; immutable avoids file locks and is faster if the file is not changing.
    uri = f"{DB_PATH.resolve().as_uri()}?mode=ro&immutable=1"
    conn = sqlite3.connect(uri, uri=True, check_same_thread=False, factory=ReadOnlyConnection)

    # Return tuples by default so CSV export stays simple.
    try:
        conn.execute("PRAGMA mmap_size = 2147483648;")   # 2GB
        conn.execute("PRAGMA cache_size = -500000;")     # ~500MB page cache
        conn.execute("PRAGMA temp_store = MEMORY;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        conn.execute("PRAGMA read_uncommitted = ON;")
    except Exception:
        pass

    # Keep operator scripts independent of any Flask request.
    from flask import has_request_context
    if has_request_context():
        from cfor.access.web import guard_sql
        guard_sql(conn)
    return conn


def transaction_record_scope(form=None, default: str = "default") -> str:
    """Return the allowlisted transaction-record scope requested by a query."""
    fallback = default if default in TRANSACTION_RECORD_SCOPES else "default"
    value = str((form or {}).get("record_scope", fallback) or fallback).strip()
    return value if value in TRANSACTION_RECORD_SCOPES else fallback


def transaction_source(form=None, default: str = "default") -> str:
    """Return a trusted SQLite relation for the requested transaction scope."""
    return TRANSACTION_RECORD_SCOPES[transaction_record_scope(form, default)]


def normalize_search_text(text: str) -> str:
    """
    Mirrors the database build script's simple normalized text approach:
    lowercase, replace ampersand, remove punctuation, collapse spaces.
    """
    text = (text or "").strip().lower()
    text = text.replace("&", " and ")
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def normalize_name(text: str) -> str:
    text = normalize_search_text(text)
    if not text:
        return ""

    parts = text.split()
    suffixes = {"jr", "sr", "ii", "iii", "iv", "v"}

    while parts and parts[-1] in suffixes:
        parts.pop()

    if len(parts) >= 3:
        parts = [
            p for i, p in enumerate(parts)
            if not (0 < i < len(parts) - 1 and len(p) == 1)
        ]

    return " ".join(parts)


def parse_id_list(text: str) -> List[str]:
    """
    Parse filer IDs, transaction IDs, committee IDs, etc.
    Keeps digit-only tokens.
    """
    tokens = re.split(r"[,\s;]+", (text or "").strip())
    out, seen = [], set()

    for t in tokens:
        d = re.sub(r"\D", "", t)
        if d and d not in seen:
            seen.add(d)
            out.append(d)

    return out


def html_escape(s: str) -> str:
    return (
        (s or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
