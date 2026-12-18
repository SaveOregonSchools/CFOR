"""Local sidecar storage for investigator review labels and notes."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterable

from flask import abort, g, has_request_context, url_for

from cfor.access import web as access
from cfor.common import PROJECT_ROOT, html_escape


DEFAULT_REVIEWS_DB = PROJECT_ROOT / "data" / "cfor_reviews.db"
REVIEW_LABELS = {
    "unreviewed": "Unreviewed",
    "follow_up": "Follow up",
    "interesting": "Interesting",
    "explained": "Explained",
    "false_positive": "False positive",
}


def _personal_key(account: int) -> str:
    """Bind a random workspace to an identity, even across moves and password changes.

    An independent store can reuse both numeric ids and names. Neither is safe as
    a file name. The CFOR-specific table travels with snapshots of the store.
    """
    lookup = "SELECT workspace FROM cfor_review_keys WHERE account=?"
    with access.store().connect() as db:
        exists = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='cfor_review_keys'"
        ).fetchone()
        row = db.execute(lookup, (account,)).fetchone() if exists else None
    if row is None:
        with access.store().connect(write=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS cfor_review_keys(
                account INTEGER PRIMARY KEY REFERENCES identities(id),
                workspace TEXT UNIQUE NOT NULL
            )""")
            db.execute("INSERT INTO cfor_review_keys VALUES (?,?) ON CONFLICT(account) DO NOTHING",
                       (account, secrets.token_hex(24)))
            row = db.execute(lookup, (account,)).fetchone()
    if not re.fullmatch("[0-9a-f]{48}", row[0]):
        raise RuntimeError("Invalid investigation workspace.")
    return row[0]


def current_reviews_db_path() -> Path:
    base = Path(os.getenv("CFOR_REVIEWS_DB_PATH", str(DEFAULT_REVIEWS_DB))).expanduser()
    if not has_request_context():
        return base  # Offline operator tools continue to use the original sidecar.
    actor = access.principal()
    if not actor or actor.temporary:
        abort(403)
    if not access.personal_reviews():
        return base
    if "review_key" not in g:
        g.review_key = _personal_key(actor.id)
    return base.parent / (base.name + ".users") / (g.review_key + ".db")


def connect_reviews() -> sqlite3.Connection:
    path = current_reviews_db_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    try:
        _initialize(conn)
    except Exception:
        conn.close()
        raise
    return conn


@contextmanager
def review_connection():
    """Commit or roll back the transaction, then release the file handle."""
    with closing(connect_reviews()) as conn, conn:
        yield conn


def _initialize(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS finding_reviews (
            finding_id TEXT PRIMARY KEY,
            source_module TEXT NOT NULL,
            pattern_type TEXT NOT NULL,
            first_date TEXT,
            last_date TEXT,
            committee_ids TEXT,
            transaction_ids TEXT,
            explanation TEXT,
            interest_score REAL,
            investigation_name TEXT NOT NULL DEFAULT 'Unfiled',
            review_label TEXT NOT NULL DEFAULT 'unreviewed',
            notes TEXT,
            excluded INTEGER NOT NULL DEFAULT 0,
            exclusion_reason TEXT,
            ai_summary TEXT,
            ai_model TEXT,
            ai_generated_at TEXT,
            finding_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (review_label IN (
                'unreviewed', 'follow_up', 'interesting',
                'explained', 'false_positive'
            ))
        );

        CREATE INDEX IF NOT EXISTS idx_finding_reviews_investigation
            ON finding_reviews(investigation_name, updated_at);
        CREATE INDEX IF NOT EXISTS idx_finding_reviews_label
            ON finding_reviews(review_label, updated_at);

        CREATE TABLE IF NOT EXISTS investigations (
            investigation_key TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            summary TEXT,
            status TEXT NOT NULL DEFAULT 'open',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status IN ('open', 'paused', 'closed'))
        );
        """
    )
    existing_columns = {
        row[1] for row in conn.execute("PRAGMA table_info(finding_reviews)")
    }
    migrations = {
        "interest_score": "ALTER TABLE finding_reviews ADD COLUMN interest_score REAL",
        "excluded": "ALTER TABLE finding_reviews ADD COLUMN excluded INTEGER NOT NULL DEFAULT 0",
        "exclusion_reason": "ALTER TABLE finding_reviews ADD COLUMN exclusion_reason TEXT",
        "ai_summary": "ALTER TABLE finding_reviews ADD COLUMN ai_summary TEXT",
        "ai_model": "ALTER TABLE finding_reviews ADD COLUMN ai_model TEXT",
        "ai_generated_at": "ALTER TABLE finding_reviews ADD COLUMN ai_generated_at TEXT",
    }
    for column, sql in migrations.items():
        if column not in existing_columns:
            conn.execute(sql)
    existing_investigations = {
        row[0]
        for row in conn.execute(
            """SELECT DISTINCT investigation_name FROM finding_reviews
               EXCEPT SELECT name FROM investigations"""
        ).fetchall()
        if row[0]
    }
    for name in existing_investigations:
        cleaned_name = str(name).strip()[:120] or "Unfiled"
        conn.execute(
            """
            INSERT OR IGNORE INTO investigations (
                investigation_key, name, summary, status, created_at, updated_at
            ) VALUES (?, ?, '', 'open',
                      STRFTIME('%Y-%m-%dT%H:%M:%SZ', 'now'),
                      STRFTIME('%Y-%m-%dT%H:%M:%SZ', 'now'))
            """,
            (investigation_key(cleaned_name), cleaned_name),
        )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_finding_reviews_excluded "
        "ON finding_reviews(excluded, finding_id)"
    )
    # Older builds clipped ID columns even though the saved payload contained
    # the complete lists. Recover them at read time without rewriting reviews.
    conn.execute("""
        CREATE TEMP VIEW review_evidence AS
        SELECT *,
            CASE WHEN LENGTH(committee_ids) = 1000 AND json_valid(finding_json)
                 THEN COALESCE(json_extract(finding_json, '$.committee_ids'), committee_ids)
                 ELSE committee_ids END AS full_committee_ids,
            CASE WHEN LENGTH(transaction_ids) = 4000 AND json_valid(finding_json)
                 THEN COALESCE(json_extract(finding_json, '$.transaction_ids'), transaction_ids)
                 ELSE transaction_ids END AS full_transaction_ids
        FROM finding_reviews
    """)
    conn.commit()


def investigation_key(name: str) -> str:
    normalized = " ".join((name or "Unfiled").strip().casefold().split()) or "unfiled"
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def _ensure_investigation(
    conn: sqlite3.Connection,
    name: str,
    summary: str = "",
    status: str = "",
) -> str:
    cleaned_name = (name or "Unfiled").strip()[:120] or "Unfiled"
    requested_status = status if status in {"open", "paused", "closed"} else ""
    insert_status = requested_status or "open"
    key = investigation_key(cleaned_name)
    conn.execute(
        """
        INSERT INTO investigations (
            investigation_key, name, summary, status, created_at, updated_at
        ) VALUES (?, ?, ?, ?,
                  STRFTIME('%Y-%m-%dT%H:%M:%SZ', 'now'),
                  STRFTIME('%Y-%m-%dT%H:%M:%SZ', 'now'))
        ON CONFLICT(investigation_key) DO UPDATE SET
            name = excluded.name,
            summary = CASE
                WHEN excluded.summary <> '' THEN excluded.summary
                ELSE investigations.summary
            END,
            status = CASE WHEN ? <> '' THEN excluded.status ELSE investigations.status END,
            updated_at = STRFTIME('%Y-%m-%dT%H:%M:%SZ', 'now')
        """,
        (
            key,
            cleaned_name,
            (summary or "").strip()[:4000],
            insert_status,
            requested_status,
        ),
    )
    return key


def stable_finding_id(source_module: str, payload: dict) -> str:
    stable_payload = {
        "source_module": source_module,
        "pattern_type": payload.get("pattern_type", ""),
        "first_date": payload.get("first_date", ""),
        "last_date": payload.get("last_date", ""),
        "committee_ids": payload.get("committee_ids", ""),
        "transaction_ids": payload.get("transaction_ids", ""),
    }
    encoded = json.dumps(
        stable_payload, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:20]


def save_finding_review(
    *,
    finding_id: str,
    source_module: str,
    finding_json: str,
    investigation_name: str,
    review_label: str,
    notes: str,
) -> None:
    if review_label not in REVIEW_LABELS:
        raise ValueError("Unknown review label.")
    payload = json.loads(finding_json)
    if not isinstance(payload, dict):
        raise ValueError("Finding payload must be a JSON object.")
    expected_id = stable_finding_id(source_module, payload)
    if finding_id != expected_id:
        raise ValueError("Finding identifier does not match its evidence payload.")

    investigation_name = (investigation_name or "Unfiled").strip()[:120] or "Unfiled"
    notes = (notes or "").strip()[:4000]

    with review_connection() as conn:
        _ensure_investigation(conn, investigation_name)
        conn.execute(
            """
            INSERT INTO finding_reviews (
                finding_id,
                source_module,
                pattern_type,
                first_date,
                last_date,
                committee_ids,
                transaction_ids,
                explanation,
                interest_score,
                investigation_name,
                review_label,
                notes,
                finding_json,
                created_at,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                      STRFTIME('%Y-%m-%dT%H:%M:%SZ', 'now'),
                      STRFTIME('%Y-%m-%dT%H:%M:%SZ', 'now'))
            ON CONFLICT(finding_id) DO UPDATE SET
                investigation_name = excluded.investigation_name,
                review_label = excluded.review_label,
                notes = excluded.notes,
                committee_ids = excluded.committee_ids,
                transaction_ids = excluded.transaction_ids,
                ai_summary = CASE WHEN finding_json = excluded.finding_json THEN ai_summary END,
                ai_model = CASE WHEN finding_json = excluded.finding_json THEN ai_model END,
                ai_generated_at = CASE WHEN finding_json = excluded.finding_json THEN ai_generated_at END,
                finding_json = excluded.finding_json,
                explanation = excluded.explanation,
                interest_score = excluded.interest_score,
                updated_at = STRFTIME('%Y-%m-%dT%H:%M:%SZ', 'now')
            """,
            (
                finding_id,
                source_module[:80],
                str(payload.get("pattern_type", ""))[:120],
                str(payload.get("first_date", ""))[:20],
                str(payload.get("last_date", ""))[:20],
                str(payload.get("committee_ids", "")),
                str(payload.get("transaction_ids", "")),
                str(payload.get("explanation", ""))[:4000],
                float(payload["interest_score"])
                if payload.get("interest_score") not in (None, "")
                else None,
                investigation_name,
                review_label,
                notes,
                json.dumps(payload, sort_keys=True, separators=(",", ":")),
            ),
        )


def create_investigation(name: str, summary: str = "") -> str:
    with review_connection() as conn:
        return _ensure_investigation(conn, name, summary, "open")


def update_investigation(
    key: str,
    *,
    name: str,
    summary: str,
    status: str,
) -> str:
    cleaned_name = (name or "Unfiled").strip()[:120] or "Unfiled"
    with review_connection() as conn:
        current = conn.execute(
            "SELECT name FROM investigations WHERE investigation_key = ?", (key,)
        ).fetchone()
        if not current:
            raise ValueError("Investigation was not found.")
        new_key = _ensure_investigation(conn, cleaned_name, summary, status)
        if current["name"] != cleaned_name:
            conn.execute(
                "UPDATE finding_reviews SET investigation_name = ?, "
                "updated_at = STRFTIME('%Y-%m-%dT%H:%M:%SZ', 'now') "
                "WHERE investigation_name = ?",
                (cleaned_name, current["name"]),
            )
            if new_key != key:
                conn.execute(
                    "DELETE FROM investigations WHERE investigation_key = ?", (key,)
                )
        return new_key


def update_finding_review(
    finding_id: str,
    *,
    investigation_name: str,
    review_label: str,
    notes: str,
    excluded: bool,
    exclusion_reason: str,
) -> str:
    if review_label not in REVIEW_LABELS:
        raise ValueError("Unknown review label.")
    cleaned_name = (investigation_name or "Unfiled").strip()[:120] or "Unfiled"
    with review_connection() as conn:
        _ensure_investigation(conn, cleaned_name)
        cursor = conn.execute(
            """
            UPDATE finding_reviews
            SET investigation_name = ?, review_label = ?, notes = ?,
                excluded = ?, exclusion_reason = ?,
                updated_at = STRFTIME('%Y-%m-%dT%H:%M:%SZ', 'now')
            WHERE finding_id = ?
            """,
            (
                cleaned_name,
                review_label,
                (notes or "").strip()[:4000],
                1 if excluded else 0,
                (exclusion_reason or "").strip()[:1000],
                finding_id,
            ),
        )
        if cursor.rowcount != 1:
            raise ValueError("Finding was not found.")
    return investigation_key(cleaned_name)


def store_ai_summary(finding_id: str, summary: str, model: str) -> None:
    with review_connection() as conn:
        cursor = conn.execute(
            """
            UPDATE finding_reviews
            SET ai_summary = ?, ai_model = ?,
                ai_generated_at = STRFTIME('%Y-%m-%dT%H:%M:%SZ', 'now'),
                updated_at = STRFTIME('%Y-%m-%dT%H:%M:%SZ', 'now')
            WHERE finding_id = ?
            """,
            ((summary or "").strip()[:12000], (model or "").strip()[:120], finding_id),
        )
        if cursor.rowcount != 1:
            raise ValueError("Finding was not found.")


def get_finding(finding_id: str) -> sqlite3.Row | None:
    with review_connection() as conn:
        return conn.execute(
            "SELECT * FROM review_evidence WHERE finding_id = ?", (finding_id,)
        ).fetchone()


def get_investigation(key: str) -> sqlite3.Row | None:
    with review_connection() as conn:
        return conn.execute(
            "SELECT * FROM investigations WHERE investigation_key = ?", (key,)
        ).fetchone()


def findings_for_investigation(key: str) -> list[sqlite3.Row]:
    with review_connection() as conn:
        investigation = conn.execute(
            "SELECT name FROM investigations WHERE investigation_key = ?", (key,)
        ).fetchone()
        if not investigation:
            return []
        return conn.execute(
            """
            SELECT * FROM review_evidence
            WHERE investigation_name = ?
            ORDER BY excluded, updated_at DESC, finding_id
            """,
            (investigation["name"],),
        ).fetchall()


def list_investigations() -> list[sqlite3.Row]:
    with review_connection() as conn:
        return conn.execute(
            """
            SELECT
                i.investigation_key,
                i.name,
                i.summary,
                i.status,
                i.created_at,
                i.updated_at,
                COUNT(f.finding_id) AS finding_count,
                SUM(CASE WHEN f.review_label = 'follow_up' THEN 1 ELSE 0 END) AS follow_up_count,
                SUM(CASE WHEN f.review_label = 'interesting' THEN 1 ELSE 0 END) AS interesting_count,
                SUM(CASE WHEN f.review_label = 'false_positive' THEN 1 ELSE 0 END) AS false_positive_count,
                SUM(CASE WHEN f.excluded = 1 THEN 1 ELSE 0 END) AS excluded_count,
                MAX(f.updated_at) AS last_finding_update
            FROM investigations AS i
            LEFT JOIN finding_reviews AS f ON f.investigation_name = i.name
            GROUP BY i.investigation_key, i.name, i.summary, i.status,
                     i.created_at, i.updated_at
            ORDER BY
                CASE i.status WHEN 'open' THEN 0 WHEN 'paused' THEN 1 ELSE 2 END,
                COALESCE(MAX(f.updated_at), i.updated_at) DESC,
                i.name
            """
        ).fetchall()


def feedback_summary() -> list[sqlite3.Row]:
    with review_connection() as conn:
        return conn.execute(
            """
            SELECT
                pattern_type,
                SUM(review_label <> 'unreviewed') AS reviewed_count,
                SUM(review_label IN ('interesting', 'follow_up')) AS useful_count,
                SUM(review_label = 'explained') AS explained_count,
                SUM(review_label = 'false_positive') AS false_positive_count,
                SUM(excluded = 1) AS excluded_count,
                ROUND(100.0 * SUM(review_label = 'false_positive')
                      / NULLIF(SUM(review_label <> 'unreviewed'), 0), 1)
                    AS false_positive_pct
            FROM finding_reviews
            WHERE review_label <> 'unreviewed' OR excluded = 1
            GROUP BY pattern_type
            ORDER BY reviewed_count DESC, pattern_type
            """
        ).fetchall()


def all_excluded_ids(source_module: str) -> set[str]:
    """Load once before a detector ranks, groups or caps its candidates."""
    with review_connection() as conn:
        return {
            row[0] for row in conn.execute(
                "SELECT finding_id FROM finding_reviews WHERE excluded=1 AND source_module=?",
                (source_module,),
            )
        }


def excluded_finding_ids(finding_ids: Iterable[str]) -> set[str]:
    values = sorted({value for value in finding_ids if value})
    if not values:
        return set()
    excluded = set()
    with review_connection() as conn:
        for start in range(0, len(values), 900):
            batch = values[start:start + 900]
            placeholders = ",".join("?" for _ in batch)
            rows = conn.execute(
                f"SELECT finding_id FROM finding_reviews "
                f"WHERE excluded = 1 AND finding_id IN ({placeholders})",
                batch,
            )
            excluded.update(row[0] for row in rows)
    return excluded


def filter_excluded_rows(rows: list[tuple], finding_id_index: int = -2) -> list[tuple]:
    excluded = excluded_finding_ids(row[finding_id_index] for row in rows)
    return [row for row in rows if row[finding_id_index] not in excluded]


def review_action_html(source_module: str, payload: dict) -> tuple[str, str]:
    finding_id = stable_finding_id(source_module, payload)
    finding_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    options = "".join(
        f'<option value="{html_escape(value)}">{html_escape(label)}</option>'
        for value, label in REVIEW_LABELS.items()
    )
    action = url_for("save_review") if has_request_context() else "/reviews/save"
    return finding_id, f"""
      <form class="review-form" method="post" action="{html_escape(action)}">
        {access.csrf_field()}
        <input type="hidden" name="finding_id" value="{html_escape(finding_id)}">
        <input type="hidden" name="source_module" value="{html_escape(source_module)}">
        <input type="hidden" name="finding_json" value="{html_escape(finding_json)}">
        <label>Label<select name="review_label">{options}</select></label>
        <label>Investigation<input name="investigation_name" value="Unfiled" maxlength="120"></label>
        <label>Notes<input name="notes" maxlength="4000" placeholder="Optional"></label>
        <button type="submit">Save</button>
      </form>
    """
