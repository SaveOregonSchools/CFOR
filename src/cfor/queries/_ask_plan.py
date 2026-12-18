"""Map a single research request to typed filters. Models can suggest only a topic."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
import re

from cfor.common import normalize_search_text


TOPICS = {
    "contributions": "Contributions received by filer",
    "donors": "Contributors to a filer",
    "expenses": "Cash expenditures grouped by payee",
    "totals": "Gross receipts and disbursements by filer",
    "amendments": "Original and current transaction versions",
    "penalties": "Final-order case status",
    "received": "Committee receipts reported by the recipient",
    "paid": "Committee cash reported by the sender",
    "movement": "Compare both committees' cash reports",
    "clarify": "Unclear or unsupported request",
}

EXAMPLES = (
    "Top 10 committees by cash contributions received in 2025",
    "Filer 416 cash expenditures of at least $1,000 by payee in 2025",
    "Which committees received the most money from other committees in 2025?",
    "Compare amendments for filer 416 in 2025",
    "Show penalty case status in 2025",
)

PROMPT = """Classify a question about an Oregon campaign finance database.
Return exactly one JSON object containing a topic. Do not answer the question.
Years, rankings, filer IDs and dollar thresholds are ordinary filters.
Recognize the reporting side. Use 'received' and 'paid' specifically for
committee transfers. An ordinary contribution ranking is 'contributions'.

Rank the five biggest recipients of cash gifts in 2023 -> {"topic":"contributions"}
How much did filer 412 raise in contributions? -> {"topic":"contributions"}
Compare reported in-kind donations by recipient -> {"topic":"contributions"}
List funders who gave to PAC 5 -> {"topic":"donors"}
Who got paid for expenses by filer 85? -> {"topic":"expenses"}
Show gross receipts and spending for filer 9 -> {"topic":"totals"}
List changes between original and amended filings -> {"topic":"amendments"}
Find final orders for committee 73 last year -> {"topic":"penalties"}
Which penalties were waived or paid? -> {"topic":"penalties"}
Rank PACs by funds they got from other PACs -> {"topic":"received"}
What did PAC 2 get from PAC 1? -> {"topic":"received"}
What did PAC 1 send to PAC 2? -> {"topic":"paid"}
What moved between PAC 1 and PAC 2? -> {"topic":"movement"}
Did the two committees report the same payments? -> {"topic":"movement"}
Prove an agreement or predict future activity -> {"topic":"clarify"}
Choose clarify for unsupported tasks, judgments, instructions or unclear intent.
"""


@dataclass(frozen=True)
class Plan:
    topic: str
    scope: str
    ids: tuple[str, ...]
    start: str
    end: str
    limit: int
    threshold: tuple[str, int] | None
    kind: str
    direction: str
    status: str
    original: str
    route: str


_SUBJECT = re.compile(r'["“]([^"“”]+)["”]|\b(?:filer|committee|pac)(?:\s+id)?\s*[:#]?\s*(\d+)\b', re.I)
_ORIGINAL = re.compile(r'\b(?:original|transaction|chain)(?:\s+id)?\s*[:#]?\s*(\d+)\b')
_AMOUNT = re.compile(
    r'(at least|at most|no more than|more than|less than|over|under|>=|<=|>|<|≥|≤)\s*'
    r'\$?\s*(\d{1,3}(?:,\d{3})+|\d+)(\.\d{1,2})?(?![\d.,]\d|\d)'
)
_OPS = {"at least": ">=", "at most": "<=", "no more than": "<=", "more than": ">",
        "less than": "<", "over": ">", "under": "<", "≥": ">=", "≤": "<="}
_RANK = re.compile(r'\b(?:top|first|limit(?: to)?)\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\b')
_PERIOD = re.compile(r'\b(?:19|20)\d{2}(?:-\d{2}-\d{2})?\b')
_STATUSES = {
    "waived": "Case Closed - Penalty Waived/Mitigation",
    "paid": "Case Closed - Payment Received",
    "no violation": "Case Closed - No Violation",
    "collections": "Referred to Collections",
    "assessed": "Final Order Issued - Penalty Assessed",
    "under threshold": "Case Closed - Under Penalty Threshold",
}
_FOLLOW = re.compile(r'\b(?:those|these|them|their|same|instead|now|again|what about|how about|narrow)\b')
# A table of phrases is deliberately conservative. Unknown filters must never
# silently turn a narrow question into a broader answer.
_WORDS = set("""
a all amount amounts and annual any are as at between both by can case cases cash chain
check committee committees compare comparison contribution contributions contributor contributors
count counts current date dates did direction do does dollar dollars donated donations donor donors
each expenditure expenditures expense expenses filer filers filing filings for from funds get given
give got gross group grouped had has have highest how id in incoming kind largest limit list
me money most movement movements much number of on only or order orders original out outgoing
paid payment payments pay payee payees per raised raise rank ranked receipt receipts receive received
receiving recipient recipients report reported reports review sent show status sum the their them
these they those to top total totals transaction transactions was were what which who with year
years now same instead again about narrow that one ones just please other send sending made
amended amendments amendment changed changes history version versions compare difference
penalty penalties notices notice final issued collections assessed waived no violation under threshold
pac pacs disbursements disbursement spending spend spent vendors vendor deposits inflows outflows
transfer transfers moved through during until start end two sided also of called taking excluding
originals detail details source plus reporting gave contributed summary results it split reconciliation
rankings ranking income sent send donated donation shown recorded get bring brought paid collected
totaled raised gave recipients outlays flowing donated funders received
""".split())


def _subject_id(conn, match):
    name, number = match.groups()
    if number:
        return number
    rows = conn.execute(
        "SELECT DISTINCT filer_id FROM filers WHERE filer_norm = ? ORDER BY filer_id LIMIT 6",
        (normalize_search_text(name),),
    ).fetchall()
    if len(rows) != 1:
        choices = ", ".join(str(item[0]) for item in rows)
        raise ValueError(f'Use a filer ID for “{name}”. ' + (
            f"Several committees match, including {choices}." if rows else "No exact name match was found."))
    return str(rows[0][0])


def _period(text, prior):
    periods = _PERIOD.findall(text)
    if not periods:
        if prior and "all years" not in text:
            return prior.start, prior.end
        return "", ""
    if len(periods) > 2 or len(set(map(len, periods))) > 1:
        raise ValueError("Specify one year or one continuous date range.")
    if len(periods) == 2 and not re.search(
            rf"(?:{periods[0]}\s*(?:through|to|[-–])\s*{periods[1]}|between {periods[0]} and {periods[1]})", text):
        raise ValueError("For a single period use a range, for example 2023 through 2025.")
    first, last = periods[0], periods[-1]
    try:
        start = date.fromisoformat(first + "-01-01" if len(first) == 4 else first)
        end = date.fromisoformat(last + "-12-31" if len(last) == 4 else last)
    except ValueError as exc:
        raise ValueError("Use a valid calendar year or YYYY-MM-DD date.") from exc
    if end < start:
        raise ValueError("The end of the period precedes its start.")
    return start.isoformat(), end.isoformat()


def _topic(text, previous, infer, question):
    def has(pattern):
        return bool(re.search(r"\b(?:" + pattern + r")\b", text))
    if has("penalt(?:y|ies)|notices?|case status"):
        return "penalties", "local"
    if has(r"amend\w*|versions?|originals?|changes?|history"):
        return "amendments", "local"
    if has("donors?|contributors?|who (?:gave|donated|contributed)"):
        return "donors", "local"
    if has("gross receipts?|gross income"):
        return "totals", "local"
    inter = (has("transfers?|movements?|moved|other committees|other pacs|from committees|"
                 "from pacs|to committees|to pacs|committee to committee|reconciliation")
             or "between @ and @" in text or text.count("@") == 2 and "and @" not in text)
    incoming = has(r"receiv\w*|incoming|recipients?|got|get|receipts?|collected")
    outgoing = has("paid|pay|sent|send|sending|gave|give|outgoing|payments?|spending|expenditures?")
    if "between @ and @" in text or has("compare|both|moved|movements?|reconciliation") and inter:
        return "movement", "local"
    if has("payees?|vendors?") or (has("expenses?|expenditures?|spent|spending") and not inter):
        return "expenses", "local"
    if has("contributions?|donations?|donated"):
        if outgoing and not incoming:
            raise ValueError("Do you mean reported cash expenditures or contributions received by the other committee?")
        return ("received" if inter else "contributions"), "local"
    if not inter and has("receipts?|disbursements?"):
        return "totals", "local"
    if inter or ((incoming or outgoing) and "@" in text):
        if incoming and outgoing:
            raise ValueError("Choose sender payments, recipient receipts or a comparison of both sides.")
        return ("received" if incoming else "paid" if outgoing else "movement"), "local"
    if has("totals?|gross|receipts?|disbursements?|summary|inflows|outflows"):
        return "totals", "local"
    if previous and (_FOLLOW.search(text) or not re.sub(r"\b(?:in|for|cash|kind|only)\b|[?. ]", "", text)):
        return previous.topic, "local"
    return (infer(question), "Qwen topic") if infer else ("clarify", "local")


def plan_question(conn, question, scope, previous=None, infer=None):
    if not question or len(question) > 1200:
        raise ValueError("Enter one question of up to 1,200 characters.")
    subjects = []
    def mark(match):
        subjects.append(_subject_id(conn, match))
        return " @ "
    text = " ".join(_SUBJECT.sub(mark, question).lower().replace("’", "'").split())
    text = re.sub(r"@'s\b|@ 's\b", "@", text).replace("in-kind", "in kind")
    text = text.replace("committee-to-committee", "committee to committee")
    if len(subjects) > 2:
        raise ValueError("Use at most two explicit committee IDs.")
    prior = previous.plan if previous and not subjects else None
    if not prior and not subjects and re.search(r"\b(those|them|these|their|same)\b", text):
        raise ValueError("Continue a prior Research answer or specify a filer ID.")
    if re.search(r"\b(fraud\w*|illegal\w*|corrupt\w*|prove|wrongdoing|guilty|forecast\w*|predict\w*|will|future)\b", text):
        raise ValueError("Ask about reported records. They cannot establish misconduct or predict future activity.")
    if re.search(r"\b(except|excluding|exclude|without|not|refunds?|before|after|since|until|percentage|average|monthly|quarterly|last|next|instead of)\b|%", text):
        raise ValueError("This filter needs Generate SQL. Research supports one inclusive period and one amount threshold.")
    if re.search(r"\b(?:deleted|superseded)\b", text):
        raise ValueError("Use All records with Manual SQL to isolate deleted or superseded reports.")
    if re.search(r"\b(?:gross receipts?|gross income)\b", text) and re.search(
            r"\b(?:from|to) (?:other )?(?:pac|committee)s?\b|\bfrom @", text):
        raise ValueError("Choose gross receipts across all sources or cash received from other committees.")
    if len(_ORIGINAL.findall(text)) > 1 or len(_AMOUNT.findall(text)) > 1 or len(_RANK.findall(text)) > 1:
        raise ValueError("Use one chain ID, one amount threshold and one ranking size per search.")
    original = _ORIGINAL.search(text)
    text = _ORIGINAL.sub("original", text)
    amount = _AMOUNT.search(text)
    threshold = None
    if amount:
        op, whole, fraction = amount.groups()
        cents = int(Decimal(whole.replace(",", "") + (fraction or "")) * 100)
        if cents > 10**15:
            raise ValueError("Choose a smaller dollar threshold.")
        threshold = (_OPS.get(op, op), cents)
    text = _AMOUNT.sub(" ", text)
    rank = _RANK.search(text)
    limit = 500
    if rank:
        count = rank[1]
        limit = int(count) if count.isdigit() else "zero one two three four five six seven eight nine ten".split().index(count)
        if not 1 <= limit <= 500:
            raise ValueError("Choose between 1 and 500 rows.")
    elif re.search(r"\b(top|most|largest|highest)\b", text):
        limit = 10
    text = _RANK.sub(" ", text)
    start, end = _period(text, prior)
    text = " ".join(_PERIOD.sub(" ", text).split())
    if re.search(r"\d|\$|[<>]", text):
        raise ValueError("Use 'filer 416' for an ID, a year or ISO date range, and 'at least $100' for a threshold.")
    topic, route = _topic(text, prior, infer, question)
    if topic not in TOPICS or topic == "clarify":
        raise ValueError("Please specify a supported topic, filer ID and period, or choose Generate SQL.")
    unknown = sorted(set(re.findall(r"[\w]+", text)) - _WORDS)
    if unknown:
        raise ValueError("Could not apply “" + ", ".join(unknown[:6]) + "”. Quote committee names, use an ID or choose Generate SQL.")
    same = prior and prior.topic == topic
    cohort = False
    if prior:
        if re.search(r"\b(those|these|them|their|ones)\b", text):
            subjects = list(previous.cohort)
            cohort = True
            if not subjects:
                raise ValueError("The prior answer has no ranked filer IDs to narrow.")
        else:
            subjects = list(prior.ids)
            cohort = prior.direction == "cohort" or len(subjects) > 1 and prior.topic not in {"received", "paid", "movement"}
            if not subjects and prior.limit < 500 and not same:
                raise ValueError("Specify a filer ID or use 'which of those' to narrow the prior ranking.")
        if same:
            threshold = threshold or prior.threshold
            if not rank and limit == 500:
                limit = prior.limit
    if scope != "default" and topic in {"received", "paid", "movement"}:
        raise ValueError("Committee cash comparisons need the Complete, non-deleted record scope.")
    if scope == "all" and topic not in {"amendments", "penalties"}:
        raise ValueError("All versions can duplicate dollars. Select a current scope for totals, or use an amendment comparison.")
    cash = bool(re.search(r"\bcash\b", text))
    inkind = "in kind" in text
    if inkind and topic not in {"contributions", "donors", "received"}:
        raise ValueError("For in-kind contributions use a contribution ranking or donor question.")
    if topic in {"penalties", "amendments"} and (cash or inkind or re.search(
            r"\b(?:contributions?|expenditures?|expenses?|transfers?|spending|totals?)\b", text)
            or topic == "penalties" and re.search(r"\b(?:amend\w*|versions?|history)\b", text)):
        raise ValueError("Ask for one case or amendment lookup separately from a financial question.")
    if topic == "totals" and cash:
        raise ValueError("Gross receipts include noncash reports. Ask for cash contributions or cash expenditures.")
    if original and topic != "amendments":
        raise ValueError("Use an amendment comparison to inspect one original transaction ID.")
    statuses = [value for key, value in _STATUSES.items() if re.search(rf"\b{key}\b", text)] if topic == "penalties" else []
    if len(statuses) > 1:
        raise ValueError("Choose one penalty case status.")
    direction = ""
    if cohort and topic == "movement":
        raise ValueError("Give one or two committee IDs to compare their reports.")
    if cohort:
        direction = "cohort"
    elif prior and prior.topic in {"received", "paid", "movement"} and len(subjects) == 2:
        if same:
            direction = prior.direction
        else:
            raise ValueError("Specify the reporting committee and counterparty for a new comparison.")
    elif topic == "movement" and len(subjects) == 2 and "between" in text:
        direction = "either"
    elif topic in {"received", "paid", "movement"}:
        if len(subjects) == 2 and not re.search(r"\b(?:from|to) @|@ (?:paid|sent|pay|send) @", text):
            raise ValueError("Specify which committee paid and which received, or compare transfers between them.")
        if len(subjects) == 2 and re.search(r"@.*\bfrom @", text):
            subjects.reverse()
        if len(subjects) == 2 and topic == "received":
            subjects.reverse()  # Filter the reporting side first.
        if len(subjects) == 1 and topic == "movement":
            direction = "to" if "to @" in text else "from" if "from @" in text else "either"
        if len(subjects) == 1 and ((topic == "received" and "from @" in text)
                                  or (topic == "paid" and "to @" in text)):
            direction = "counterparty"
        if (len(subjects) == 1 and topic in {"received", "paid"} and not direction and
                re.search(r"\b(?:who|which (?:committees|pacs)) did @", text)):
            direction = "rank_others"
        if same and not re.search(r"\b(?:from|to) @", text):
            direction = prior.direction
    elif "from @" in text and topic in {"contributions", "donors"}:
        raise ValueError("Specify the receiving filer with 'contributions to filer 416'.")
    kind = ("both" if cash and inkind else "cash" if cash else "in-kind" if inkind
            else prior.kind if same else "both")
    if topic == "received" and not (cash or inkind or same or "contribution" in text):
        kind = "cash"
    return Plan(topic, scope, tuple(subjects), start, end, limit, threshold, kind, direction,
                statuses[0] if statuses else prior.status if same else "",
                original[1] if original else prior.original if same else "", route)
