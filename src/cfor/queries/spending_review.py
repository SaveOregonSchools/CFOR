"""Compare individual payee names with the same committee's dated roles."""

from __future__ import annotations

from collections import defaultdict
from contextlib import closing
from datetime import date
from decimal import Decimal
from itertools import groupby
import math
import re
import sqlite3

from cfor.common import connect_ro, html_escape
from cfor.queries import _pattern_tools as tools
from cfor.queries._limits import row_limit
from cfor.review_store import review_action_html, stable_finding_id


HEADERS = [
    "interest_score", "pattern_type", "first_date", "last_date",
    "committee_ids", "committee_name", "payee", "roles", "cash_total",
    "transaction_count", "payment_days", "period", "committee_cash_spending",
    "share_percent", "attester_name_matches", "transaction_ids",
    "statement_ids", "statement_history", "payment_details", "explanation",
    *tools.ASSESSMENT_HEADERS, "finding_id", "review_action",
]
META = {
    "key": "spending_review",
    "name": "Payee and Committee Role Matches",
    "description": (
        "Compare individual payee names with committee roles on the payment date. "
        "Review repeat spending, its share of cash expenditures and the reported purposes."
    ),
    "trusted_html_columns": ["review_action"],
    "headers": HEADERS,
}
ROLES = {
    "Treasurer", "Campaign Account Signer", "Committee Director",
    "Candidate", "Controlling Candidate", "Chief Petitioner",
}
PAYMENT_TYPES = {
    "other": "Without reimbursement wording",
    "reimbursement": "With reimbursement wording",
    "all": "Both, grouped separately",
}
# Include mixed-purpose reports in the reimbursement category rather than
# attributing any part of them to personal compensation.
REIMBURSEMENT = re.compile(r"\b(?:reimb\w*|re-imb\w*|refund\w*|repay\w*|repaid)\b", re.I)
FILING_WORK = re.compile(
    r"\b(?:c\s*&\s*e reporting|treasurer services|compliance services|bookkeeping)\b", re.I
)


def _defaults(form):
    year = date.today().year - 1
    return {"start_date": f"{year}-01-01", "end_date": f"{year}-12-31",
            "min_amount": "1000", "min_days": "2", "min_share": "0", "max_rows": "100",
            "payment_type": "other", "committee_id": "", **dict(form or {})}


def render_fields(form):
    f = {k: html_escape(str(v)) for k, v in _defaults(form).items()}
    choices = "".join(
        f'<option value="{key}"{" selected" if key == f["payment_type"] else ""}>{label}</option>'
        for key, label in PAYMENT_TYPES.items()
    )
    return f"""
    <div class="row">
      <label>Committee ID<br><input name="committee_id" inputmode="numeric"
        value="{f['committee_id']}" placeholder="All committees"></label>
      <label>Start date<br><input type="date" required name="start_date" value="{f['start_date']}"></label>
      <label>End date<br><input type="date" required name="end_date" value="{f['end_date']}"></label>
      <label>Cash payments<br><select name="payment_type">{choices}</select></label>
    </div>
    <div class="row">
      <label>Minimum group total ($)<br><input type="number" min="0" step=".01" required
        name="min_amount" value="{f['min_amount']}"></label>
      <label>Minimum payment days<br><input type="number" min="1" max="1830" required
        name="min_days" value="{f['min_days']}"></label>
      <label>Minimum share (%)<br><input type="number" min="0" max="100" step=".01" required
        name="min_share" value="{f['min_share']}"></label>
      <label>Maximum findings<br><input type="number" min="1" max="500"
        name="max_rows" value="{f['max_rows']}"></label>
    </div>
    <p class="hint">Search up to 366 days statewide or 1,830 for one committee.
      Share uses the committee’s positive cash expenditures for the full period.
      Matches require the full name and a statement covering the entire payment day.
      A shared name alone cannot establish identity. Ordinary pay for work or expenses
      can explain a match. Check statement coverage before drawing conclusions.</p>
    """


def _hundredths(value, label, upper):
    if not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,2})?", str(value).strip()):
        raise ValueError(f"Enter a nonnegative {label} with up to two decimal places.")
    number = Decimal(str(value))
    if number > upper:
        raise ValueError(f"Enter a {label} up to {upper:,}.")
    return int(number * 100)


def _options(form):
    f = _defaults(form)
    committee = f["committee_id"].strip()
    if committee and not re.fullmatch("[0-9]+", committee):
        raise ValueError("Enter one numeric committee ID or leave it blank.")
    try:
        start = date.fromisoformat(f["start_date"])
        end = date.fromisoformat(f["end_date"])
    except (TypeError, ValueError) as exc:
        raise ValueError("Enter valid start and end dates.") from exc
    if start > end:
        raise ValueError("Start date must be on or before end date.")
    if (end - start).days >= (1830 if committee else 366):
        raise ValueError("Search up to 366 days statewide or 1,830 days for one committee.")
    if not re.fullmatch(r"[0-9]{1,4}", str(f["min_days"])) or not 1 <= int(f["min_days"]) <= 1830:
        raise ValueError("Enter a minimum payment day count from 1 to 1,830.")
    if f["payment_type"] not in PAYMENT_TYPES:
        raise ValueError("Choose a listed cash payment group.")
    return dict(committee_id=committee, start_date=start.isoformat(), end_date=end.isoformat(),
                min_cents=_hundredths(f["min_amount"], "group total", 999_999_999_999),
                min_bps=_hundredths(f["min_share"], "percentage", 100),
                min_days=int(f["min_days"]), payment_type=f["payment_type"],
                max_rows=row_limit(f, default=100, maximum=500))


def _name(text):
    # Keep accents, punctuation, initials and suffixes. Loose matching can
    # merge a parent with a child or two people with different middle initials.
    words = (text or "").casefold().split()
    if sum(sum(c.isalpha() for c in word) >= 2 for word in words) < 2:
        return ""
    return " ".join(words)


def _statements(conn, opts):
    if not conn.execute("PRAGMA table_info(committee_statement_people)").fetchone():
        raise ValueError("Import the Oregon Statement of Organization history before searching.")
    # Keep all approved intervals, even those lacking a usable role. A second
    # covering statement makes the match ambiguous.
    rows = conn.execute("""
        SELECT s.committee_id, s.statement_id, s.statement_type, s.effective_at,
               s.expiration_at, p.person_name, p.role
        FROM committee_statements s
        LEFT JOIN committee_statement_people p ON p.statement_id = s.statement_id
        WHERE s.status = 'Approved'
          AND (:committee_id = '' OR s.committee_id = :committee_id)
          AND substr(s.effective_at, 1, 10) <= :end_date
          AND (s.expiration_at IS NULL OR s.expiration_at > :start_date)
        ORDER BY s.committee_id, s.statement_id, p.role, p.person_name
    """, opts)
    indexed = defaultdict(dict)
    for committee, sid, kind, start, end, person, role in rows:
        people = indexed[committee].setdefault(sid, (start, end, defaultdict(set)))[2]
        if kind in ("Original", "Amendment") and role in ROLES and (key := _name(person)):
            people[key].add(role)
    return indexed


def _by_committee(conn, indexed, opts):
    # Use the filer/date index and stay below SQLite's older parameter limit.
    ids = [k for k, stmts in indexed.items() if any(people for _, _, people in stmts.values())]
    for offset in range(0, len(ids), 900):
        batch = ids[offset:offset + 900]
        reports = conn.execute(f"""
            SELECT FILER_ID, TRAN_ID, FILER, tran_date_iso, contributor_payee, book_type,
                   CAST(ROUND(amount_num * 100) AS INTEGER) AS cents, purpose_codes,
                   purp_desc, source_note, attest_by_name, is_committee_transaction
            FROM transactions
            WHERE FILER_ID IN ({','.join('?' for _ in batch)}) AND tran_date_iso BETWEEN ? AND ?
              AND SUBTYPE = 'Cash Expenditure' AND amount_num > 0 AND has_amount_issue = 0
            ORDER BY FILER_ID, tran_date_iso, TRAN_ID
        """, [*batch, opts["start_date"], opts["end_date"]])
        yield from groupby(reports, key=lambda tx: tx["FILER_ID"])


def _payments(reports, statements, opts):
    # Count each payment once regardless of how many roles match.
    # Gross includes all payees in the period, even on days without coverage.
    gross = 0
    groups = defaultdict(list)
    for tx in reports:
        gross += tx["cents"]
        if (tx["book_type"] != "Individual" or tx["is_committee_transaction"]
                or not tx["TRAN_ID"] or not tx["cents"]):
            continue
        name = _name(tx["contributor_payee"])
        if not name:
            continue
        day = tx["tran_date_iso"]
        overlapping = [sid for sid, (start, end, _) in statements.items()
                       if start[:10] <= day and (end is None or end > day + " 00:00")]
        if len(overlapping) != 1:
            continue
        sid = overlapping[0]
        start, end, names = statements[sid]
        if (start > day + " 00:00" or (end and end[:10] <= day) or name not in names):
            continue
        fields = ("purpose_codes", "purp_desc", "source_note")
        wording = any(REIMBURSEMENT.search(tx[k] or "") for k in fields)
        kind = "reimbursement" if wording else "other"
        if opts["payment_type"] in ("all", kind):
            groups[name, kind].append((tx, sid))
    return gross, groups


def _details(tx, sid):
    purpose = " / ".join((tx[k] or "").strip() for k in ("purpose_codes", "purp_desc")
                         if (tx[k] or "").strip()) or "No code or description"
    if REIMBURSEMENT.search(tx["source_note"] or ""):
        purpose += " (reimbursement or repayment wording in note)"
    return (f"#{tx['TRAN_ID']} on {tx['tran_date_iso']} ${tx['cents'] / 100:,.2f} "
            f"under statement #{sid} · {purpose}")


def _finding(committee, statements, key, records, gross, opts):
    name, kind = key
    txs = [tx for tx, _ in records]
    days = len({tx["tran_date_iso"] for tx in txs})
    total = sum(tx["cents"] for tx in txs)
    if (days < opts["min_days"] or total < opts["min_cents"]
            or total * 10000 < opts["min_bps"] * gross):
        return None
    share = total / gross
    # Prioritize concentration (40), recurring dates (25) and scale (35).
    # An attester match or missing narrative adds no points.
    score = round(40 * share + min(days * 5, 25) + min(35, 7 * math.log10(1 + total / 100)))
    sids = sorted({sid for _, sid in records})
    history, roles = [], set()
    for sid in sids:
        start, end, people = statements[sid]
        roles.update(people[name])
        history.append(f"#{sid} ({start} to {end or 'open in extract'}) "
                       + ", ".join(sorted(people[name])))
    roles_text = ", ".join(sorted(roles))
    attesters = sum(_name(tx["attest_by_name"]) == name for tx in txs)
    period = f"{opts['start_date']} through {opts['end_date']}"
    payee = txs[-1]["contributor_payee"].strip()
    filer = txs[-1]["FILER"] or "Committee"
    cash = f"{total / 100:,.2f}"
    spending = f"{gross / 100:,.2f}"
    explanation = (
        f"{filer} ({committee}) reported ${cash} across {len(txs)} cash "
        f"payment{'s' if len(txs) != 1 else ''} to {payee}. That name also appears on "
        f"the committee’s statements as {roles_text}."
    )
    reason = (
        f"{days} payment day{'s' if days != 1 else ''}, ${cash} and {100 * share:.2f}% of "
        f"${spending} in reported cash expenditures for {period}."
    )
    quality = (
        "Full name and dated statement match only. Verify identity and role dates. "
        "The filing attester may differ from the person authorizing payment."
    )
    pattern = "Payee and committee role match"
    if kind == "reimbursement":
        pattern += " with reimbursement wording"
        queue = "Reimbursement wording"
        next_check = ("The payee may have advanced legitimate expenses. Check the underlying "
                      "purchases and receipts. Avoid counting both reports as separate costs.")
    else:
        queue = "Payee name match"
        if all("Treasurer" in statements[sid][2][name] and FILING_WORK.search(tx["purp_desc"] or "")
               for tx, sid in records):
            # A paid treasurer may be the only expense during a quiet period.
            score = round(score * 0.25)
            queue = "Filing services wording"
            reason += (" Reduced by 75% because every description mentions filing or "
                       "bookkeeping work and the name appears as treasurer.")
        next_check = ("Routine payroll or contracted services can explain a match. Verify work, "
                      "contracts, invoices and independent approval. Check for unmarked reimbursements.")
    return {
        "interest_score": score, "pattern_type": pattern,
        "first_date": txs[0]["tran_date_iso"], "last_date": txs[-1]["tran_date_iso"],
        "committee_ids": committee, "committee_name": filer, "payee": payee,
        "roles": roles_text, "cash_total": cash, "transaction_count": len(txs),
        "payment_days": days, "period": period, "committee_cash_spending": spending,
        "share_percent": f"{share * 100:.2f}", "attester_name_matches": attesters,
        "transaction_ids": ", ".join(str(tx["TRAN_ID"]) for tx in txs),
        "statement_ids": ", ".join(map(str, sids)), "statement_history": " | ".join(history),
        "payment_details": " | ".join(_details(tx, sid) for tx, sid in records),
        "explanation": explanation, "review_queue": queue, "evidence_quality": quality,
        "ranking_reason": reason, "other_candidates": 0, "next_check": next_check,
    }


def _results(form):
    opts = _options(form)
    findings = []
    with closing(connect_ro()) as conn:
        conn.row_factory = sqlite3.Row
        indexed = _statements(conn, opts)
        for committee, reports in _by_committee(conn, indexed, opts):
            statements = indexed[committee]
            gross, groups = _payments(reports, statements, opts)
            for key, records in groups.items():
                finding = _finding(committee, statements, key, records, gross, opts)
                if finding:
                    findings.append(finding)
    ranked = tools.eligible(META["key"], findings, opts)
    ranked.sort(key=lambda f: (-f["interest_score"], f["committee_ids"], f["transaction_ids"]))
    return ranked[:opts["max_rows"]]


def run(form):
    rows = []
    for finding in _results(form):
        finding_id, action = review_action_html(META["key"], finding)
        rows.append((*[finding[k] for k in HEADERS[:-2]], finding_id, action))
    return HEADERS, rows


def export_headers(form):
    return HEADERS[:-1]


def export_rows(form):
    for finding in _results(form):
        yield (*[finding[k] for k in HEADERS[:-2]], stable_finding_id(META["key"], finding))
