"""Case-oriented views and evidence packages for saved CFOR findings."""

from __future__ import annotations

import csv
import io
import json
import math
import re
from collections import defaultdict
from typing import Iterable

from cfor.common import connect_ro, html_escape
from cfor.review_store import (
    findings_for_investigation,
    get_finding,
    get_investigation,
    store_ai_summary,
)


def _ids(value: str | None) -> list[str]:
    return list(dict.fromkeys(re.findall(r"\d+", value or "")))


def _database_names(conn, committee_ids: Iterable[str]) -> dict[str, str]:
    values = sorted(set(committee_ids))
    if not values:
        return {}
    placeholders = ",".join("?" for _ in values)
    try:
        rows = conn.execute(
            f"SELECT filer_id, filer FROM filers WHERE filer_id IN ({placeholders})",
            values,
        ).fetchall()
    except Exception:
        return {}
    return {str(row[0]): str(row[1] or f"Committee {row[0]}") for row in rows}


def _transaction_evidence(conn, transaction_ids: Iterable[str]) -> list[dict]:
    values = sorted(set(transaction_ids))
    if not values:
        return []
    placeholders = ",".join("?" for _ in values)
    try:
        rows = conn.execute(
            f"""
            SELECT
                TRAN_ID,
                tran_date_iso,
                filed_date_iso,
                due_date_iso,
                FILER_ID,
                FILER,
                CONTRIBUTOR_PAYEE_COMMITTEE_ID,
                CONTRIBUTOR_PAYEE,
                transaction_direction,
                amount_num,
                SUBTYPE,
                TRAN_STATUS,
                ORIGINAL_ID,
                ATTEST_BY_NAME,
                FILED_BY_NAME
            FROM transactions
            WHERE TRAN_ID IN ({placeholders})
            ORDER BY tran_date_iso, TRAN_ID
            """,
            values,
        ).fetchall()
    except Exception:
        return []

    output = []
    for row in rows:
        direction = row[8]
        if direction == "money_out":
            source_id, source_name = row[4], row[5]
            target_id, target_name = row[6], row[7]
        elif direction == "money_in" and row[6]:
            source_id, source_name = row[6], row[7]
            target_id, target_name = row[4], row[5]
        else:
            source_id, source_name = row[4], row[5]
            target_id, target_name = row[6], row[7]
        output.append(
            {
                "transaction_id": str(row[0] or ""),
                "date": str(row[1] or ""),
                "filed_date": str(row[2] or ""),
                "due_date": str(row[3] or ""),
                "source_id": str(source_id or ""),
                "source_name": str(source_name or ""),
                "target_id": str(target_id or ""),
                "target_name": str(target_name or ""),
                "amount": float(row[9] or 0),
                "subtype": str(row[10] or ""),
                "status": str(row[11] or ""),
                "original_id": str(row[12] or ""),
                "attested_by": str(row[13] or ""),
                "filed_by": str(row[14] or ""),
            }
        )
    return output


def _penalty_evidence(conn, committee_ids: Iterable[str]) -> list[dict]:
    values = sorted(set(committee_ids))
    if not values:
        return []
    placeholders = ",".join("?" for _ in values)
    try:
        rows = conn.execute(
            f"""
            SELECT case_number, filer_id, filer_name, violation, penalty_amount,
                   status, final_order_date, violation_month, violation_year
            FROM campaign_finance_penalties
            WHERE filer_id IN ({placeholders})
            ORDER BY final_order_date DESC, case_number
            """,
            values,
        ).fetchall()
    except Exception:
        return []
    return [
        {
            "case_number": str(row[0] or ""),
            "filer_id": str(row[1] or ""),
            "filer_name": str(row[2] or ""),
            "violation": str(row[3] or ""),
            "amount": float(row[4] or 0),
            "status": str(row[5] or ""),
            "date": str(row[6] or ""),
            "violation_period": f"{row[7] or ''} {row[8] or ''}".strip(),
        }
        for row in rows
    ]


def _network_svg(transactions: list[dict], committee_names: dict[str, str]) -> str:
    edges: dict[tuple[str, str], dict] = {}
    seen_reports: set[tuple[str, str, str, float]] = set()
    for row in transactions:
        source, target = row["source_id"], row["target_id"]
        if not source or not target or source == target:
            continue
        report_key = (row["date"], source, target, round(row["amount"], 2))
        if report_key in seen_reports:
            continue
        seen_reports.add(report_key)
        key = (source, target)
        edge = edges.setdefault(key, {"amount": 0.0, "count": 0})
        edge["amount"] += row["amount"]
        edge["count"] += 1
        committee_names.setdefault(source, row["source_name"] or f"Committee {source}")
        committee_names.setdefault(target, row["target_name"] or f"Committee {target}")
    nodes = sorted(
        {value for pair in edges for value in pair},
        key=lambda value: (-sum(value in pair for pair in edges), value),
    )[:18]
    node_set = set(nodes)
    edges = {key: value for key, value in edges.items() if set(key) <= node_set}
    if not nodes:
        return '<p class="empty-state">No committee-to-committee transactions are attached to this case yet.</p>'

    width, height = 900, 520
    center_x, center_y = width / 2, height / 2
    radius = min(width, height) * 0.36
    positions = {}
    for index, committee_id in enumerate(nodes):
        angle = -math.pi / 2 + (2 * math.pi * index / len(nodes))
        positions[committee_id] = (
            center_x + radius * math.cos(angle),
            center_y + radius * math.sin(angle),
        )

    parts = [
        f'<svg class="money-network" viewBox="0 0 {width} {height}" role="img" '
        'aria-label="Committee money movement network">',
        '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" '
        'markerWidth="6" markerHeight="6" orient="auto-start-reverse">'
        '<path d="M 0 0 L 10 5 L 0 10 z"></path></marker></defs>',
    ]
    max_amount = max((edge["amount"] for edge in edges.values()), default=1)
    for (source, target), edge in edges.items():
        x1, y1 = positions[source]
        x2, y2 = positions[target]
        line_width = 1.5 + 5 * math.sqrt(edge["amount"] / max_amount)
        parts.append(
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'stroke-width="{line_width:.1f}" marker-end="url(#arrow)">'
            f'<title>${edge["amount"]:,.2f} across {edge["count"]} attached transaction(s)</title></line>'
        )
    for committee_id in nodes:
        x, y = positions[committee_id]
        name = committee_names.get(committee_id, f"Committee {committee_id}")
        short_name = name if len(name) <= 27 else name[:24] + "..."
        parts.extend(
            [
                f'<g class="network-node"><circle cx="{x:.1f}" cy="{y:.1f}" r="34">'
                f'<title>{html_escape(name)} ({html_escape(committee_id)})</title></circle>',
                f'<text x="{x:.1f}" y="{y - 4:.1f}">{html_escape(short_name)}</text>',
                f'<text class="node-id" x="{x:.1f}" y="{y + 13:.1f}">{html_escape(committee_id)}</text></g>',
            ]
        )
    parts.append("</svg>")
    return "".join(parts)


def build_case_data(key: str) -> dict | None:
    investigation = get_investigation(key)
    if investigation is None:
        return None
    findings = [dict(row) for row in findings_for_investigation(key)]
    committee_ids = sorted(
        {value for finding in findings for value in _ids(finding["committee_ids"])}
    )
    transaction_ids = sorted(
        {value for finding in findings for value in _ids(finding["transaction_ids"])}
    )
    committee_names: dict[str, str] = {}
    transactions: list[dict] = []
    penalties: list[dict] = []
    try:
        conn = connect_ro()
        try:
            committee_names = _database_names(conn, committee_ids)
            transactions = _transaction_evidence(conn, transaction_ids)
            penalties = _penalty_evidence(conn, committee_ids)
        finally:
            conn.close()
    except Exception:
        pass

    timeline = [
        {
            "date": row["date"],
            "event_type": "Transaction",
            "identifier": row["transaction_id"],
            "description": (
                f"{row['source_name'] or row['source_id']} to "
                f"{row['target_name'] or row['target_id']}"
            ),
            "amount": row["amount"],
            "detail": row["subtype"],
        }
        for row in transactions
    ]
    timeline.extend(
        {
            "date": row["date"],
            "event_type": "Penalty final order",
            "identifier": row["case_number"],
            "description": f"{row['filer_name']}: {row['violation']}",
            "amount": row["amount"],
            "detail": row["status"],
        }
        for row in penalties
    )
    timeline.sort(key=lambda row: (row["date"], row["event_type"], row["identifier"]))
    return {
        "investigation": dict(investigation),
        "findings": findings,
        "committee_names": committee_names,
        "transactions": transactions,
        "penalties": penalties,
        "timeline": timeline,
        "network_svg": _network_svg(transactions, committee_names),
        "active_findings": sum(not row["excluded"] for row in findings),
        "excluded_findings": sum(bool(row["excluded"]) for row in findings),
        "total_amount": sum(row["amount"] for row in transactions),
    }


def evidence_csv(case: dict) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(
        [
            "record_type", "record_id", "date", "name_or_source", "target",
            "amount", "status_or_label", "description", "source_module",
        ]
    )
    def safe(values):
        return [
            "'" + value
            if isinstance(value, str) and value[:1] in {"=", "+", "-", "@"}
            else value
            for value in values
        ]

    for row in case["findings"]:
        writer.writerow(safe(
            [
                "finding", row["finding_id"], row["first_date"],
                row["committee_ids"], "", row["interest_score"] or "",
                row["review_label"], row["explanation"], row["source_module"],
            ]
        ))
    for row in case["transactions"]:
        writer.writerow(safe(
            [
                "transaction", row["transaction_id"], row["date"],
                f"{row['source_name']} ({row['source_id']})",
                f"{row['target_name']} ({row['target_id']})", row["amount"],
                row["status"], row["subtype"], "Oregon transaction export",
            ]
        ))
    for row in case["penalties"]:
        writer.writerow(safe(
            [
                "penalty", row["case_number"], row["date"],
                f"{row['filer_name']} ({row['filer_id']})", "", row["amount"],
                row["status"], row["violation"], "Oregon Open Data",
            ]
        ))
    return buffer.getvalue()


def generate_ai_brief(finding_id: str) -> tuple[str, str]:
    finding = get_finding(finding_id)
    if finding is None:
        raise ValueError("Finding was not found.")
    try:
        payload = json.loads(finding["finding_json"])
    except (TypeError, json.JSONDecodeError):
        payload = {}
    transaction_records = []
    penalty_records = []
    try:
        conn = connect_ro()
        try:
            transaction_records = _transaction_evidence(
                conn, _ids(finding["transaction_ids"])
            )
            case_number = str(payload.get("case_number") or "").strip()
            if case_number:
                try:
                    row = conn.execute(
                        """
                        SELECT case_number, filer_id, filer_name, violation,
                               penalty_amount, status, final_order_date,
                               violation_month, violation_year
                        FROM campaign_finance_penalties
                        WHERE case_number = ?
                        """,
                        (case_number,),
                    ).fetchone()
                except Exception:
                    row = None
                if row:
                    penalty_records.append(
                        {
                            "case_number": str(row[0] or ""),
                            "filer_id": str(row[1] or ""),
                            "filer_name": str(row[2] or ""),
                            "violation": str(row[3] or ""),
                            "amount": float(row[4] or 0),
                            "status": str(row[5] or ""),
                            "date": str(row[6] or ""),
                            "violation_period": f"{row[7] or ''} {row[8] or ''}".strip(),
                        }
                    )
        finally:
            conn.close()
    except Exception:
        pass

    brief_transactions = [
        {
            key: row[key]
            for key in (
                "transaction_id", "date", "filed_date", "due_date",
                "source_id", "source_name", "target_id", "target_name",
                "amount", "subtype", "status", "original_id",
            )
        }
        for row in transaction_records
    ]
    evidence = {
        "pattern_type": finding["pattern_type"],
        "dates": [finding["first_date"], finding["last_date"]],
        "committee_ids": _ids(finding["committee_ids"]),
        "transaction_ids": _ids(finding["transaction_ids"]),
        "detector_explanation": finding["explanation"],
        "interest_score": finding["interest_score"],
        "review_label": finding["review_label"],
        "detector_payload": payload,
        "attached_transaction_records": brief_transactions,
        "attached_penalty_record": penalty_records,
    }
    from cfor.queries.ask_database import OLLAMA_MODEL, _call_messages

    model = OLLAMA_MODEL
    if not model:
        raise ValueError("OLLAMA_MODEL is not configured in .env.")
    system = """
You are assisting a campaign-finance researcher. Write a concise evidence brief
of no more than 500 words using only the supplied record. The attached transaction
records are authoritative for transaction-ID, date, party, direction, and amount
mapping. The detector explanation is a summary and must not be used to invent a
mapping. Separate observed facts from inferences, list plausible benign
explanations, and recommend concrete follow-up checks. A temporal sequence does
not trace particular dollars through an account, and the brief must say so when
relevant. A filed_date is only the recorded filing date, not an attestation date,
transaction date, or due date. Quote subtype labels without inferring their legal,
accounting, or operational meaning. Never characterize conduct as illegal, improper, concealed, or
coordinated. Never add facts, people, relationships, statutes, deadlines, or
reporting requirements that are not explicitly in the record. Use plain-text
headings with no markdown symbols: Observed facts, Possible interpretations,
Benign explanations, Follow-up checks, Limits.
    """.strip()
    status, response = _call_messages(
        [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(evidence, indent=2)},
        ],
        model,
    )
    if status != "ok":
        raise RuntimeError(response)
    store_ai_summary(finding_id, response, model)
    return response, model
