"""Local sidecar storage for investigator review labels and notes."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from pathlib import Path

from cfor.common import PROJECT_ROOT, html_escape


DEFAULT_REVIEWS_DB = PROJECT_ROOT / "data" / "cfor_reviews.db"
REVIEW_LABELS = {
    "unreviewed": "Unreviewed",
    "follow_up": "Follow up",
    "interesting": "Interesting",
    "explained": "Explained",
    "false_positive": "False positive",
}


def current_reviews_db_path() -> Path:
    return Path(
        os.getenv("CFOR_REVIEWS_DB_PATH", str(DEFAULT_REVIEWS_DB))
    ).expanduser()


def connect_reviews() -> sqlite3.Connection:
    path = current_reviews_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    _initialize(conn)
    return conn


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
            investigation_name TEXT NOT NULL DEFAULT 'Unfiled',
            review_label TEXT NOT NULL DEFAULT 'unreviewed',
            notes TEXT,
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
        """
    )
    conn.commit()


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

    with connect_reviews() as conn:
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
                investigation_name,
                review_label,
                notes,
                finding_json,
                created_at,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                      STRFTIME('%Y-%m-%dT%H:%M:%SZ', 'now'),
                      STRFTIME('%Y-%m-%dT%H:%M:%SZ', 'now'))
            ON CONFLICT(finding_id) DO UPDATE SET
                investigation_name = excluded.investigation_name,
                review_label = excluded.review_label,
                notes = excluded.notes,
                finding_json = excluded.finding_json,
                explanation = excluded.explanation,
                updated_at = STRFTIME('%Y-%m-%dT%H:%M:%SZ', 'now')
            """,
            (
                finding_id,
                source_module[:80],
                str(payload.get("pattern_type", ""))[:120],
                str(payload.get("first_date", ""))[:20],
                str(payload.get("last_date", ""))[:20],
                str(payload.get("committee_ids", ""))[:1000],
                str(payload.get("transaction_ids", ""))[:4000],
                str(payload.get("explanation", ""))[:4000],
                investigation_name,
                review_label,
                notes,
                json.dumps(payload, sort_keys=True, separators=(",", ":")),
            ),
        )


def review_action_html(source_module: str, payload: dict) -> tuple[str, str]:
    finding_id = stable_finding_id(source_module, payload)
    finding_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    options = "".join(
        f'<option value="{html_escape(value)}">{html_escape(label)}</option>'
        for value, label in REVIEW_LABELS.items()
    )
    return finding_id, f"""
      <form class="review-form" method="post" action="/reviews/save">
        <input type="hidden" name="finding_id" value="{html_escape(finding_id)}">
        <input type="hidden" name="source_module" value="{html_escape(source_module)}">
        <input type="hidden" name="finding_json" value="{html_escape(finding_json)}">
        <label>Label<select name="review_label">{options}</select></label>
        <label>Investigation<input name="investigation_name" value="Unfiled" maxlength="120"></label>
        <label>Notes<input name="notes" maxlength="4000" placeholder="Optional"></label>
        <button type="submit">Save</button>
      </form>
    """
