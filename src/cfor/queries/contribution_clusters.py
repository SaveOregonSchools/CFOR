"""Screen individual receipts for equal amounts with a common reported employer."""

from collections import Counter, defaultdict
from contextlib import closing
from datetime import date
from decimal import Decimal, InvalidOperation
from itertools import groupby
import sqlite3

from cfor.common import connect_ro, html_escape, normalize_search_text
from cfor.queries import _pattern_tools as tools


HEADERS = [
    "interest_score", "pattern_type", "first_date", "last_date", "recipient",
    "reported_employer", "distinct_names", "matching_reports", "total_reported",
    "amounts_and_names", "day_reports_at_these_amounts", "day_reports_all_amounts",
    "names_on_three_or_more_dates", "transaction_ids", "explanation",
    *tools.ASSESSMENT_HEADERS, "finding_id", "review_action",
]
META = {
    "key": "contribution_clusters",
    "name": "Employer Contribution Clusters",
    "description": (
        "Find equal individual cash contributions to one recipient on the same day "
        "with the same reported employer. Compare other receipts and repeat giving."
    ),
    "headers": HEADERS,
    "trusted_html_columns": ["review_action"],
}
QUEUES = {"all": "All clusters", "focused": "Focused matches", "context": "Wider activity"}
# Punctuation and spaces have already been normalized by the importer.
PLACEHOLDERS = {
    "n a", "na", "none", "unknown", "not employed", "unemployed", "self",
    "self employed", "retired", "not applicable", "not provided", "not available",
    "not disclosed", "information requested", "requested", "pending", "student",
    "homemaker", "anonymous", "undisclosed", "withheld", "no employer",
}


def _dates():
    today = date.today()
    return f"{today.year - 1}-01-01", today.isoformat()


def render_fields(form):
    form = form or {}
    start, end = _dates()

    def field(key, default=""):
        return html_escape(str(form.get(key, default)))

    queues = "".join(
        f'<option value="{key}"{" selected" if form.get("queue") == key else ""}>{value}</option>'
        for key, value in QUEUES.items()
    )
    return f"""
    <div class="row">
      <label>Recipient committee ID<br><input name="committee_id" value="{field('committee_id')}" inputmode="numeric" placeholder="All recipients"></label>
      <label>Employer contains<br><input name="employer" value="{field('employer')}"></label>
      <label>Start date<br><input type="date" name="start_date" value="{field('start_date', start)}" required></label>
      <label>End date<br><input type="date" name="end_date" value="{field('end_date', end)}" required></label>
    </div>
    <div class="row">
      <label>Minimum per contribution<br><input type="number" name="min_amount" value="{field('min_amount', '100')}" min="0.01" step="0.01" required></label>
      <label>Minimum names per amount<br><input type="number" name="min_names" value="{field('min_names', '3')}" min="3" max="500" required></label>
      <label>Review queue<br><select name="queue">{queues}</select></label>
      <label>Maximum findings<br><input type="number" name="max_rows" value="{field('max_rows', '100')}" min="1" max="1000" required></label>
    </div>
    <p class="hint">Search up to 731 days of current, complete individual cash reports.
    Matches use normalized names, exact cents and uncorrected transaction dates.
    Shared fundraisers, scheduled deductions and batch recording can create clusters.
    These records cannot establish reimbursement or identify who supplied the funds.</p>
    """


def _options(form):
    start, end = _dates()
    try:
        start = date.fromisoformat(form.get("start_date", start))
        end = date.fromisoformat(form.get("end_date", end))
    except (ValueError, TypeError):
        raise ValueError("Enter a valid start and end date.") from None
    if not 0 <= (end - start).days < 731:
        raise ValueError("Select 1 to 731 days, with the start date first.")
    committee = form.get("committee_id", "").strip()
    if committee and not (committee.isascii() and committee.isdigit()):
        raise ValueError("Enter a single numeric recipient committee ID.")
    employer = form.get("employer", "").strip()
    if employer and not normalize_search_text(employer):
        raise ValueError("Enter an employer name with letters or numbers.")
    try:
        amount = Decimal(str(form.get("min_amount", "100")))
        if (not amount.is_finite() or not Decimal("0.01") <= amount <= 10**9
                or amount != amount.quantize(Decimal("0.01"))):
            raise ValueError
    except (ValueError, InvalidOperation):
        raise ValueError("Enter a positive dollar amount with at most two decimal places.") from None
    try:
        names, maximum = int(form.get("min_names", 3)), int(form.get("max_rows", 100))
    except (ValueError, TypeError):
        raise ValueError("Enter whole numbers for minimum names and maximum findings.") from None
    if not 3 <= names <= 500 or not 1 <= maximum <= 1000:
        raise ValueError("Use 3–500 names and 1–1,000 findings.")
    queue = form.get("queue", "all")
    if queue not in QUEUES:
        raise ValueError("Select a review queue.")
    return dict(start=start.isoformat(), end=end.isoformat(), committee=committee,
                employer=normalize_search_text(employer), minimum=int(amount * 100),
                names=names, max_rows=maximum, queue=None if queue == "all" else QUEUES[queue])


def _clusters(conn, opts):
    # Stream one recipient-day at a time. Keep other employers and small receipts
    # in the comparison even when filtering to a particular employer or amount.
    # Unary + lets SQLite prefer the date or filer/date index to the subtype index.
    params = [opts["start"], opts["end"]]
    recipient = ""
    if opts["committee"]:
        recipient = "AND FILER_ID = ?"
        params.append(opts["committee"])
    reports = conn.execute(f"""
        SELECT FILER_ID, FILER, tran_date_iso, TRAN_ID,
               CAST(ROUND(amount_num * 100) AS INTEGER) AS cents,
               contributor_payee_name_norm AS name, EMP_NAME, emp_name_norm AS employer,
               NOT_EMPLOYED, SELF_EMPLOYED
        FROM transactions
        WHERE tran_date_iso BETWEEN ? AND ? {recipient}
          AND +SUBTYPE = 'Cash Contribution' AND BOOK_TYPE = 'Individual'
          AND amount_num > 0 AND has_amount_issue = 0 AND tran_date_was_corrected = 0
          AND is_misc_transaction = 0 AND is_committee_transaction = 0
          AND TRAN_ID <> '' AND FILER_ID <> ''
        ORDER BY tran_date_iso, FILER_ID, TRAN_ID
    """, params)
    dates = Counter()
    findings = []
    for (day, filer), daily in groupby(reports, lambda r: (r["tran_date_iso"], r["FILER_ID"])):
        amounts = Counter()
        groups = defaultdict(lambda: defaultdict(list))
        seen = set()
        for row in daily:
            cents, name, employer = row["cents"], row["name"], row["employer"]
            amounts[cents] += 1
            if (row["NOT_EMPLOYED"] != "N" or row["SELF_EMPLOYED"] != "N"
                    or not name or name in PLACEHOLDERS or not employer or employer in PLACEHOLDERS
                    or opts["employer"] not in employer):
                continue
            seen.add((filer, employer, name))
            if cents >= opts["minimum"]:
                groups[employer][cents].append(row)
        dates.update(seen)
        for employer, tiers in groups.items():
            names = {c: {r["name"] for r in rows} for c, rows in tiers.items()}
            qualifying = sorted(c for c, donors in names.items() if len(donors) >= opts["names"])
            if not qualifying:
                continue
            selected = [r for c in qualifying for r in tiers[c]]
            findings.append(dict(
                pattern_type="Same-day employer cluster", first_date=day, last_date=day,
                committee_ids=filer, recipient=f"{selected[0]['FILER']} ({filer})",
                employer=employer, reported=selected[0]["EMP_NAME"] or employer,
                transaction_ids=", ".join(sorted(r["TRAN_ID"] for r in selected)),
                names=set().union(*(names[c] for c in qualifying)),
                breakdown=[f"${c / 100:,.2f} ({len(names[c])} names)" for c in qualifying],
                total=sum(r["cents"] for r in selected), reports=len(selected),
                at_amount=sum(amounts[c] for c in qualifying), daily=sum(amounts.values()),
                alternatives=[],
            ))
    for row in findings:
        row["repeat"] = sum(
            dates[row["committee_ids"], row["employer"], name] >= 3 for name in row["names"]
        )
        _assess(row, opts)
    return findings


def _assess(row, opts):
    names, count = len(row["names"]), row["reports"]
    concentration = count / row["at_amount"]
    share = count / row["daily"]
    context = []
    if concentration <= 0.5:
        context.append("common amount elsewhere that day")
    if row["daily"] >= 100 or (row["daily"] >= 20 and share < 1 / 3):
        context.append("busy receipt day")
    if names >= 10 and row["total"] < 10000 * count:
        context.append("many small contributions")
    if row["repeat"] * 2 >= names:
        context.append("frequent giving in this period")
    if names < count:
        context.append("repeated names")
    row["queue"] = QUEUES["context" if context else "focused"]
    # Rank focused matches above routine-looking activity. Do not award
    # additional size points for multiple payments under the same name.
    score = 30 * concentration + 20 * share + min(25, 3 * names) + min(25, row["total"] * names / count / 25000)
    row["score"] = round(score / 2) + (0 if context else 50)
    row["quality"] = (
        f"{names} normalized names on {count} reports. "
        "Names and employment are unverified. A shared event or payroll schedule could explain this."
    )
    row["reason"] = (
        f"{count} of {row['at_amount']} individual cash reports at these amounts, "
        f"{row['daily']} at all amounts that day. {row['repeat']} matching names appear "
        f"on at least three dates for this employer and recipient from "
        f"{opts['start']} through {opts['end']}."
    )
    if context:
        row["reason"] += " Lower priority due to " + ", ".join(context) + "."


def _query(form):
    opts = _options(form or {})
    with closing(connect_ro()) as conn:
        conn.row_factory = sqlite3.Row
        rows = _clusters(conn, opts)
    rows = tools.eligible(META["key"], rows, opts)
    rows.sort(key=lambda r: (-r["score"], -r["total"], r["first_date"], r["transaction_ids"]))
    output = []
    for row in rows[:opts["max_rows"]]:
        total = f"{row['total'] / 100:,.2f}"
        tiers = row["breakdown"]
        summary = (", ".join(tiers) if len(tiers) <= 3
                   else f"{len(tiers)} amounts each meet the minimum number of names")
        explanation = (
            f"{row['recipient']} reported ${total} in matching receipts listing "
            f"{row['reported']} as employer. {summary}."
        )
        follow_up = (
            "Check fundraiser invitations, contribution records, refunds and regular deductions. "
            "Verify the source of funds independently before drawing conclusions."
        )
        output.append((
            row["score"], row["pattern_type"], row["first_date"], row["last_date"],
            row["recipient"], row["reported"], len(row["names"]), row["reports"], total,
            ", ".join(tiers), row["at_amount"], row["daily"], row["repeat"],
            row["transaction_ids"], explanation,
            *tools.assessment_columns(META["key"], row, explanation, row["reason"], follow_up),
        ))
    return output


def run(form):
    return HEADERS, _query(form)


def export_headers(form):
    return HEADERS[:-1]


def export_rows(form):
    return [row[:-1] for row in _query(form)]
