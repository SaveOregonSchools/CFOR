"""Statewide screening of reported receipts followed by contributions.

An intermediary's own dates, independent counterparts and surrounding activity
are different evidence. A high share does not establish where the money went.
"""
from collections import defaultdict
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import sqlite3

from cfor.cash_ledger import prepare_ledger, WINDOW
from cfor.common import connect_ro, html_escape
from cfor.queries import _pattern_tools as tools
from cfor.queries._transfer_context import add_background, annotate

HEADERS = [
    "interest_score", "pattern_type", "first_date", "last_date", "committee_a",
    "committee_b", "committee_c", "receipt", "payment", "days_between",
    "window_start", "window_end", "cash_contributions", "cash_expenditures",
    "receipt_share_pct", "payment_share_pct", "similar_other_receipts",
    "similar_other_payments", "transaction_ids", "possible_reversal_ids", "explanation",
    *tools.ASSESSMENT_HEADERS, "finding_id", "review_action",
]
META = {
    "key": "rapid_transfers", "name": "Rapid Transfer Review",
    "description": "Compare a committee’s own incoming and outgoing reports with its surrounding cash activity.",
    "headers": HEADERS, "trusted_html_columns": ["review_action"],
}
QUEUES = {"all": "All matches", "focused": "Concentrated activity",
          "context": "Wider activity", "check": "Check reports first"}
PADDING = timedelta(days=7)


def _defaults():
    year = date.today().year - 1
    return {"committee_id": "", "start_date": f"{year}-01-01", "end_date": f"{year}-12-31",
            "max_days": "7", "min_amount": "1000", "min_share": "0", "max_rows": "100"}


def render_fields(form):
    fields = {k: html_escape(str((form or {}).get(k, v))) for k, v in _defaults().items()}
    queue = (form or {}).get("queue", "all")
    choices = "".join(f'<option value="{key}"{" selected" if queue == key else ""}>{label}</option>'
                      for key, label in QUEUES.items())
    checked = " checked" if (form or {}).get("show_overlaps") == "1" else ""
    parallel = " checked" if (form or {}).get("parallel") == "1" else ""
    return f"""
    <div class="row">
      <label>Committee ID on any leg<br><input name="committee_id" value="{fields['committee_id']}" placeholder="Statewide" inputmode="numeric"></label>
      <label>Start date<br><input type="date" name="start_date" value="{fields['start_date']}" required></label>
      <label>End date<br><input type="date" name="end_date" value="{fields['end_date']}" required></label>
      <label>Review queue<br><select name="queue">{choices}</select></label>
    </div>
    <div class="row">
      <label>Minimum receipt ($)<br><input type="number" name="min_amount" value="{fields['min_amount']}" min="0.01" step="0.01" required></label>
      <label>Maximum days between<br><input type="number" name="max_days" value="{fields['max_days']}" min="1" max="30" required></label>
      <label>Minimum share on each side (%)<br><input type="number" name="min_share" value="{fields['min_share']}" min="0" max="100" step="0.1" required></label>
      <label>Maximum findings<br><input type="number" name="max_rows" value="{fields['max_rows']}" min="1" max="1000" required></label>
      <label><input type="checkbox" name="show_overlaps" value="1"{checked}> Show overlapping candidates individually</label>
      <label><input type="checkbox" name="parallel" value="1"{parallel}> Only parallel routes through different committees</label>
    </div>
    <p class="hint">Search up to 366 days. B must report a receipt from A and a later contribution to C
    of 50–100% of the receipt. Each share uses B’s current positive cash reports from seven days
    before the receipt through seven days after payment, including other donors and vendors.
    Parallel routes require the same source, final recipient and receipt day, with an exact amount match within each route.
    Shares describe activity, not available funds. Check shared fundraising and transfers scheduled in advance.</p>"""


def _options(form):
    data = {k: str(form.get(k, v)).strip() for k, v in _defaults().items()}
    try:
        start, end = (date.fromisoformat(data[k]) for k in ("start_date", "end_date"))
        days, limit = int(data["max_days"]), int(data["max_rows"])
        money, share = Decimal(data["min_amount"]), Decimal(data["min_share"])
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Use valid dates and numeric search limits.") from exc
    if not 0 <= (end - start).days < 366 or start.year < 2 or end.year > 9998:
        raise ValueError("Choose an inclusive interval of 1 to 366 days.")
    if not (1 <= days <= 30 and 1 <= limit <= 1000 and share.is_finite() and 0 <= share <= 100
            and money.is_finite() and Decimal("0.01") <= money <= 1_000_000_000
            and money == money.quantize(Decimal("0.01"))):
        raise ValueError("Use 1–30 days, 1–1,000 findings, a positive receipt in cents and a share from 0 to 100.")
    focus = data["committee_id"]
    if focus and not (focus.isascii() and focus.isdecimal()):
        raise ValueError("Enter one numeric committee ID or leave it blank.")
    queue = form.get("queue", "all")
    if queue not in QUEUES:
        raise ValueError("Choose a listed review queue.")
    return dict(start=start.isoformat(), end=end.isoformat(), max_days=days, min_amount=float(money),
                min_share=share, max_rows=limit, focus=focus, queue=queue,
                show_overlaps=form.get("show_overlaps") == "1", parallel=form.get("parallel") == "1")


def _pairs(conn, opts):
    # Group dates are the earliest date on either side, so use a broad indexed
    # range here. Apply the exact interval to B's own component reports below.
    rows = conn.execute(f"""
        SELECT x.source_committee_id AS a_id, x.source_committee_name AS a,
               x.target_committee_id AS b_id, x.target_committee_name AS b,
               y.target_committee_id AS c_id, y.target_committee_name AS c,
               x.edge_id AS edge_1, y.edge_id AS edge_2,
               x.target_total AS received, y.source_total AS paid,
               x.match_status || ',' || y.match_status AS statuses,
               x.evidence_ids || ', ' || y.evidence_ids AS transaction_ids,
               x.last_date < y.first_date AS ordered,
               x.purpose_kind AS incoming_purpose
        FROM temp.cfor_cash_flows x
        JOIN temp.cfor_cash_flows y ON y.source_committee_id=x.target_committee_id
           AND y.transaction_date BETWEEN date(x.transaction_date, '-{WINDOW} days')
               AND date(x.transaction_date, '+' || (:max_days + {WINDOW}) || ' days')
        WHERE x.transaction_date BETWEEN date(:start, '-{WINDOW} days') AND :end
          AND x.target_total >= :min_amount AND y.source_total BETWEEN x.target_total / 2 AND x.target_total
          AND y.target_committee_id <> x.source_committee_id
          AND x.purpose_kind <> 'other' AND y.purpose_kind='contribution'
          AND x.match_status NOT IN ('ambiguous','cannot_evaluate')
          AND y.match_status NOT IN ('ambiguous','cannot_evaluate')
          AND (:focus = '' OR :focus IN (x.source_committee_id,x.target_committee_id,y.target_committee_id))
        LIMIT 50001
    """, {k: opts[k] for k in ("start", "end", "max_days", "min_amount", "focus")}).fetchall()
    if len(rows) > 50000:
        raise ValueError("Too many possible paths. Narrow the dates or increase the minimum receipt.")
    prepared = []
    for raw in rows:
        r = dict(raw)
        r.update(flow_ids={r["edge_1"], r["edge_2"]}, pattern_type="Rapid contribution sequence",
                 committee_ids=", ".join((r["a_id"], r["b_id"], r["c_id"])),
                 transaction_ids=", ".join(tools.split_ids(r["transaction_ids"])))
        tools.assess(r)
        prepared.append(r)
    annotate(conn, prepared)
    for r in prepared:
        if (0 < r.get("gap", 0) <= opts["max_days"] and opts["start"] <= r["first_part"]
                and r["last_part"] <= opts["end"]):
            r["first_date"], r["last_date"] = r["first_part"], r["last_part"]
            yield r


def _compare(conn, r, opts, bounds):
    left = (date.fromisoformat(r["first_part"]) - PADDING).isoformat()
    right = (date.fromisoformat(r["last_part"]) + PADDING).isoformat()
    ids = set(tools.split_ids(r["transaction_ids"]))
    # The denominator is independent of pattern filters and includes people,
    # vendors and other transactions absent from the committee-only ledger.
    receipts = payments = similar_in = similar_out = 0
    incoming, outgoing = round(r["received"] * 100), round(r["paid"] * 100)
    for tid, subtype, cents in conn.execute("""
        SELECT TRAN_ID, SUBTYPE, CAST(ROUND(amount_num * 100) AS INTEGER)
        FROM transactions WHERE FILER_ID=? AND tran_date_iso BETWEEN ? AND ?
          AND SUBTYPE IN ('Cash Contribution','Cash Expenditure') AND amount_num > 0
    """, (r["b_id"], left, right)):
        if subtype == "Cash Contribution":
            receipts += cents
            similar_in += str(tid) not in ids and 10 * abs(cents - incoming) <= incoming
        else:
            payments += cents
            similar_out += str(tid) not in ids and 10 * abs(cents - outgoing) <= outgoing
    if receipts < incoming or payments < outgoing:
        raise ValueError("The current cash reports do not cover this ledger. Check the database build.")
    if (100 * incoming < opts["min_share"] * receipts or
            100 * outgoing < opts["min_share"] * payments):
        return False
    a, b = 100 * incoming / receipts, 100 * outgoing / payments
    share = min(a, b)
    alternatives = similar_in + similar_out
    flagged = bool(r["reversal"] or not r["ordered"] or left < bounds[0] or right > bounds[1])
    if left < bounds[0] or right > bounds[1]:
        r["quality"] += ". Context extends beyond the available date range"
    if not r["ordered"]:
        r["quality"] += ". Counterparty dates overlap"
    if r["incoming_purpose"] == "unknown":
        r["quality"] += ". No explicit incoming payment purpose on the sender side"
    queue = "check" if flagged else "focused" if (share >= 20 and not alternatives
            and not r["counts"]["unmatched"] and not r["counts"]["combined"]) else "context"
    if opts["queue"] not in ("all", queue):
        return False
    # Activity share dominates. A highly active middle committee can support
    # many coincidental combinations even over a short interval.
    score = (min(45, share * .9) + 20 * outgoing / incoming + max(0, 16 - r["gap"])
             + r["support_points"] - min(25, alternatives * 5) - 30 * flagged)
    r.update(left=left, right=right, cash_in=receipts / 100, cash_out=payments / 100,
             share_in=a, share_out=b, similar_in=similar_in, similar_out=similar_out,
             queue=QUEUES[queue], score=max(0, min(100, round(score))))
    return True


def _parallel(rows, focus):
    """Require distinct intermediaries, with no reuse of an ambiguous or partial group."""
    groups = defaultdict(dict)
    for r in rows:
        if (r["paid"] != r["received"] or r["counts"]["unmatched"] or r["counts"]["combined"]
                or r["reversal"] or not r["ordered"]):
            continue
        group = groups[r["a_id"], r["c_id"], r["receipt"]]
        group.setdefault(r["b_id"], r)
    for r in rows:
        if focus and focus not in (r["a_id"], r["b_id"], r["c_id"]):
            continue
        group = groups.get((r["a_id"], r["c_id"], r["receipt"]))
        if not group or len(group) < 2 or group.get(r["b_id"]) is not r:
            continue
        peers = [p for b, p in group.items() if b != r["b_id"]]
        examples = " / ".join(
            f"committee {p['b_id']} (${p['paid']:,.2f}, reports {p['transaction_ids']})"
            for p in peers[:3]
        )
        r["quality"] += (f". {len(group)} intermediaries report same-day receipts from this source "
                         f"and later equal payments to this recipient. Other routes include {examples}.")
        yield r


def _format(r):
    parties = []
    for key in "abc":
        label = (r[key] or "Unknown committee").strip()
        suffix = f"({r[key + '_id']})"
        parties.append(label if label.endswith(suffix) else f"{label} {suffix}")
    a, b, c = parties
    summary = (f"{b} reported ${r['received']:,.2f} from {a}, then ${r['paid']:,.2f} to {c} "
               f"{r['gap']} day{'s' if r['gap'] != 1 else ''} later. "
               "Other funding or scheduled support could explain both payments.")
    reason = (f"From {r['left']} through {r['right']}, these represent {r['share_in']:.1f}% of B’s "
              f"${r['cash_in']:,.2f} in cash contributions and {r['share_out']:.1f}% of "
              f"${r['cash_out']:,.2f} in cash expenditures. Other reports within 10% of each amount "
              f"include {r['similar_in']} receipts and {r['similar_out']} payments.")
    follow = ("Check for a refund, stop payment or replacement. No amount was subtracted. " if r["reversal"] else "")
    follow += "Check the full ledger, contribution instructions, fundraising agreements and bank dates before linking the funds."
    return (r["score"], r["pattern_type"], r["first_date"], r["last_date"], *parties,
            r["received"], r["paid"], r["gap"], r["left"], r["right"], r["cash_in"], r["cash_out"],
            round(r["share_in"], 2), round(r["share_out"], 2), r["similar_in"], r["similar_out"],
            r["transaction_ids"], r["reversal"], summary,
            *tools.assessment_columns(META["key"], r, summary, reason, follow))


def run(form):
    opts = _options(form or {})
    with closing(connect_ro()) as conn:
        conn.row_factory = sqlite3.Row
        prepare_ledger(conn)
        # Keep peers visible when the user enters one intermediary's ID.
        scope = dict(opts, focus="") if opts["parallel"] else opts
        rows = tools.eligible(META["key"], _pairs(conn, scope), {})
        if not rows:
            return HEADERS, []
        bounds = tuple(conn.execute(f"""SELECT tran_date_iso FROM transactions
                       WHERE tran_date_iso IS NOT NULL ORDER BY tran_date_iso {order} LIMIT 1""").fetchone()[0]
                       for order in ("ASC", "DESC"))
        ranked = [r for r in rows if _compare(conn, r, opts, bounds)]
        ranked.sort(key=lambda r: (-r["score"], -r["received"], r["first_date"], r["transaction_ids"]))
        if opts["parallel"]:
            ranked = list(_parallel(ranked, opts["focus"]))
        selected = tools.group_ranked(ranked, opts, paths=True)
        add_background(conn, selected)
    return HEADERS, [_format(r) for r in selected]


def export_headers(form):
    return HEADERS[:-1]


def export_rows(form):
    return [row[:-1] for row in run(form)[1]]
