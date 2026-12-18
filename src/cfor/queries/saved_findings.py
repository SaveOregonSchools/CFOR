"""Review saved investigation findings and investigator labels."""

from __future__ import annotations

from typing import Iterable, List, Tuple

from flask import has_request_context, url_for

from cfor.common import html_escape
from cfor.review_store import REVIEW_LABELS, investigation_key, review_connection


META = {
    "key": "saved_findings",
    "name": "Saved Investigation Findings",
    "description": (
        "Review pattern leads saved from CFOR, grouped with an investigation name, "
        "human review label, notes, and preserved evidence identifiers."
    ),
    "run_on_get": True,
}

HEADERS = [
    "finding_id",
    "investigation_name",
    "review_label",
    "excluded",
    "pattern_type",
    "interest_score",
    "first_date",
    "last_date",
    "committee_ids",
    "transaction_ids",
    "explanation",
    "notes",
    "exclusion_reason",
    "ai_summary",
    "source_module",
    "created_at",
    "updated_at",
    "case",
]
META["headers"] = HEADERS
META["trusted_html_columns"] = ["case"]


def _label_options(selected: str) -> str:
    values = [("", "(Any)"), *REVIEW_LABELS.items()]
    return "".join(
        f'<option value="{html_escape(value)}"'
        f'{" selected" if value == selected else ""}>'
        f"{html_escape(label)}</option>"
        for value, label in values
    )


def render_fields(form) -> str:
    f = form or {}
    saved_note = (
        '<p class="success"><b>Finding saved.</b> It is listed below.</p>'
        if f.get("saved") == "1"
        else ""
    )
    return f"""
    {saved_note}
    <div class="row" style="display:flex; gap:14px; flex-wrap:wrap; align-items:end;">
      <label style="flex:1 1 240px;"><b>Investigation contains</b><br>
        <input name="investigation_name" value="{html_escape(f.get('investigation_name', ''))}" style="width:100%;">
      </label>
      <label>Review label<br>
        <select name="review_label">{_label_options(f.get('review_label', ''))}</select>
      </label>
      <label style="flex:1 1 240px;">Committee or transaction ID contains<br>
        <input name="evidence_id" value="{html_escape(f.get('evidence_id', ''))}" style="width:100%;">
      </label>
      <label>Maximum rows<br>
        <input type="number" name="max_rows" value="{html_escape(f.get('max_rows', '1000'))}" min="1" max="10000" style="width:110px;">
      </label>
    </div>
    <p class="hint">
      Review labels are investigator judgments, not legal findings. The sidecar
      review database is local at data/cfor_reviews.db unless CFOR_REVIEWS_DB_PATH is set.
    </p>
    """


def _to_int(value, default=1000) -> int:
    try:
        parsed = int(value or default)
    except (TypeError, ValueError):
        parsed = default
    return max(1, min(parsed, 10000))


def _iter_rows(form, limit=None):
    f = form or {}
    clauses: list[str] = []
    params: list[object] = []

    investigation_name = (f.get("investigation_name") or "").strip()
    if investigation_name:
        clauses.append("investigation_name LIKE ?")
        params.append(f"%{investigation_name}%")

    review_label = (f.get("review_label") or "").strip()
    if review_label in REVIEW_LABELS:
        clauses.append("review_label = ?")
        params.append(review_label)

    evidence_id = (f.get("evidence_id") or "").strip()
    if evidence_id:
        clauses.append("(full_committee_ids LIKE ? OR full_transaction_ids LIKE ?)")
        params.extend([f"%{evidence_id}%", f"%{evidence_id}%"])

    where_sql = "WHERE " + " AND ".join(clauses) if clauses else ""
    max_rows = _to_int(f.get("max_rows"))
    params.append(min(limit, max_rows) if limit is not None else max_rows)
    with review_connection() as conn:
        yield from conn.execute(
            f"""
            SELECT
                finding_id,
                investigation_name,
                review_label,
                excluded,
                pattern_type,
                interest_score,
                first_date,
                last_date,
                full_committee_ids,
                full_transaction_ids,
                explanation,
                notes,
                exclusion_reason,
                ai_summary,
                source_module,
                created_at,
                updated_at
            FROM review_evidence
            {where_sql}
            ORDER BY updated_at DESC, investigation_name, finding_id
            LIMIT ?
            """,
            params,
        )


def _query(form, limit=None) -> List[Tuple]:
    output = []
    for row in _iter_rows(form, limit):
        values = list(row)
        name = str(row[1] or "Unfiled")
        key = investigation_key(name)
        href = url_for("investigation_case", key=key) if has_request_context() else f"/investigations/{key}"
        values.append(
            f'<a class="module-button" href="{html_escape(href)}">'
            f'Open {html_escape(name)}</a>'
        )
        output.append(tuple(values))
    return output


def run(form):
    return HEADERS, _query(form)


def preview(form, limit):
    return HEADERS, _query(form, limit)


def export_rows(form) -> Iterable[Tuple]:
    for row in _iter_rows(form):
        yield tuple(row)


def export_headers(form):
    return HEADERS[:-1]
