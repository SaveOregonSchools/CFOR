"""Outside Money: recipient-side evidence, with a separate upstream funding view."""

from __future__ import annotations

import calendar
import json
import re
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal

from flask import render_template

from cfor.common import connect_ro
from cfor.db_statistics import statistics
from cfor.queries import _outside_data as data
from cfor.queries._outside_elections import COMMITTEE_TYPES, render_election_fields
from cfor.queries._outside_review import review_html

META = {
    "key": "outside_money",
    "name": "Outside Money",
    "description": "Compare funding from outside Oregon by committee, contributor and location. "
                   "Follow reported transfers back to the sending committee’s contributors.",
}
VIEWS = {
    "recipients": "Recipients", "sources": "Sources", "geography": "States & countries",
    "cities": "Cities", "timeline": "Timeline", "receipts": "Receipts", "trails": "Money trails",
}
REGIONS = {
    "outside": "Outside Oregon", "domestic": "Other US states, DC & territories",
    "international": "International", "oregon": "Oregon", "unknown": "Unknown or undisclosed",
    "all": "All locations",
}
TYPES = ("Cash Contribution", "In-Kind Contribution")
BOOKS = (
    "Individual", "Business Entity", "Labor Organization", "Political Committee",
    "Political Party Committee", "Unregistered Committee", "Candidate & Immediate Family", "Other",
)
SORT = {"amount": "Selected dollars", "share": "Selected share", "count": "Receipt count"}
RANK_SORT = {"amount": "Outside dollars", "share": "Outside share", "linked": "Transfer leads"}
RANK_DEFAULTS = {"committee_type": "PAC", "prior_min": "10000", "prior_pct": "25", "sort": "amount"}
RANK_FIELDS = ("start_date", "end_date", "filer_ids", "_limit", *RANK_DEFAULTS)
MIX = "selected selected_pct total outside outside_pct oregon other_us international unknown receipts all_receipts"
RANK = "location selected receipts recipients first_date last_date"
COLUMNS = {
    "ranking": "rank filer_id recipient names_reported outside outside_pct total unknown receipts "
               "linked transfers senders",
    "recipients": "filer_id recipient names_reported " + MIX,
    "timeline": "month " + MIX,
    "sources": "contributor contributor_id contributor_type place " + RANK,
    "geography": "place " + RANK,
    "cities": "city place " + RANK,
    "receipts": "transaction_id original_id date filed status filer_id recipient contributor contributor_id "
                "contributor_type city state country location amount source_filename source_line_number",
    "trails": "transaction_id date filer_id recipient contributor_id contributor amount "
              "upstream_outside upstream_total upstream_pct prior_outside prior_total source_filename source_line_number",
}
MONEY = set("selected total outside oregon other_us international unknown amount linked "
            "upstream_outside upstream_total prior_outside prior_total".split())
CONTEXT = "start_date end_date subtype".split()
SOURCE = "region contributor book_type focus".split()
RECIPIENT = "filer_ids filer_name committee_type election office".split()
TRAIL_FIELDS = ["upstream_id", "prior_min", "prior_pct"]
FIELDS = CONTEXT + SOURCE + RECIPIENT + TRAIL_FIELDS + ["view", "min_amount", "min_pct", "sort", "shared", "_limit"]


def _defaults():
    dates = statistics().get("dates")
    last = dates[1] if dates and dates[1] else ""
    return dict.fromkeys(FIELDS, "") | {
        "view": "recipients", "subtype": TYPES[0], "sort": "amount", "region": "outside",
        "start_date": last[:4] + "-01-01" if last else "", "end_date": last, "_limit": "50",
    }


def _focus(text):
    if not text:
        return []
    try:
        groups = json.loads(text)
        if (isinstance(groups, list) and 1 <= len(groups) <= len(data.GROUP_FIELDS)
                and all(isinstance(g, list) and g and all(isinstance(x, str) for x in g)
                        and g[0] in data.GROUP_FIELDS and len(g) == len(data.GROUP_FIELDS[g[0]]) + 1
                        for g in groups)):
            return groups
    except (ValueError, RecursionError):
        pass
    raise ValueError("Please clear the selected group and drill into the ranking again.")


def _label(groups):
    return " / ".join(" · ".join(x for x in group[1:] if x) or "Unspecified" for group in groups)


def render_fields(form):
    defaults = _defaults()
    if form.get("view") == "ranking":
        return render_template(
            "_ranking_fields.html", f=defaults | _ranking(form),
            kinds=COMMITTEE_TYPES, latest=defaults["end_date"],
        )
    values = defaults | form
    try:
        label = _label(_focus(values["focus"]))
    except ValueError:
        label = "Invalid selection"
    return render_template(
        "_outside_fields.html", f=values, views=VIEWS, regions=REGIONS, states=sorted(data.STATES),
        types=TYPES, books=BOOKS, sort=SORT, election_fields=render_election_fields(values),
        focus_label=label, latest=defaults["end_date"],
    )


def _ranking(form):
    # Only these inputs can affect the simple ranking. In particular, never
    # silently carry a contributor, in-kind or election filter into the list.
    values = RANK_DEFAULTS | {k: form[k].strip() for k in RANK_FIELDS if k in form}
    return dict(values, view="ranking")


def navigate(form):
    """POST buttons carry only the changes to the *submitted* report, never SQL."""
    if form.get("example") == "118":
        return dict(view="recipients", start_date="2024-01-01", end_date="2024-12-31",
                    filer_ids="23800, 23799", _limit=form.get("_limit", "50"))
    fields = {k: v.strip() for k, v in form.items() if k in FIELDS}
    if form.get("mode") == "simple":
        return _ranking({k: fields[k] for k in ("start_date", "end_date", "filer_ids",
                                                 "committee_type") if k in fields} | {"_limit": "25"})
    if fields.get("view") == "ranking":
        fields = _ranking(fields)
        if form.get("mode") == "advanced":
            fields.update(view="recipients", sort="amount")
            return _active_fields(fields)
    back = None
    if form.get("drill"):
        try:
            delta = json.loads(form["drill"])
        except (ValueError, RecursionError):
            delta = None
        allowed = {"view", "state", "month", "sender", "sort", "region", "contributor",
                   "book_type", "focus", "filer_ids", "min_amount", "end_date"}
        if (not isinstance(delta, dict) or not set(delta) <= allowed
                or any(not isinstance(v, str) for v in delta.values())):
            raise ValueError("Choose a result to explore.")
        if fields.get("view") == "ranking" and delta.get("view") in ("receipts", "trails"):
            back = fields.copy()
        elif form.get("back_view") == "ranking" and "sender" in delta:
            back = _ranking({k: form["back_" + k] for k in RANK_FIELDS if "back_" + k in form})
        if "sender" in delta:
            # The upstream committee must be examined independently of the recipient's filters.
            fields = {k: fields[k] for k in ("start_date", "end_date", "_limit") if k in fields}
            fields.update(filer_ids=delta.pop("sender"), region="all")
        if "state" in delta:
            fields.update(region=delta.pop("state"), focus="", contributor="", book_type="")
        if delta.get("focus"):
            # Intersect a city with a previously selected source (or vice versa).
            groups = {g[0]: g for g in _focus(fields.get("focus"))}
            for group in _focus("[" + delta["focus"] + "]"):
                groups[group[0]] = group
            delta["focus"] = json.dumps(list(groups.values()), ensure_ascii=False)
        if "month" in delta:
            day = _day(delta.pop("month") + "-01")
            last = day.replace(day=calendar.monthrange(day.year, day.month)[1])
            fields["start_date"] = max(fields.get("start_date", ""), day.isoformat())
            fields["end_date"] = min(fields.get("end_date") or last.isoformat(), last.isoformat())
        fields.update(delta)
    fields = _active_fields(fields)
    if back and fields.get("view") in ("receipts", "trails"):
        fields["back"] = back
    return fields


def _active_fields(fields):
    """Ignore controls hidden by the current view on both HTML and direct CSV requests."""
    if fields.get("view") == "ranking":
        return _ranking(fields)
    if fields.get("view") == "trails":
        for k in SOURCE:
            fields.pop(k, None)
        fields["subtype"] = TYPES[0]
    else:
        for key in TRAIL_FIELDS:
            fields.pop(key, None)
    if fields.get("view") != "sources":
        fields.pop("shared", None)
    if fields.get("view", "recipients") != "recipients":
        for key in ("min_pct", "min_amount", "sort"):
            fields.pop(key, None)
    return fields


def _day(text):
    try:
        value = date.fromisoformat(text)
        if value.isoformat() == text:
            return value
    except ValueError:
        pass
    raise ValueError("Enter valid start and end dates in YYYY-MM-DD format.")


def prior_day(text):
    return (_day(text) - timedelta(days=1)).isoformat()


def _hundredths(raw, label):
    if not raw:
        return 0
    if not re.fullmatch(r"[0-9]{1,12}(\.[0-9]{1,2})?", raw):
        raise ValueError(f"{label} must be a nonnegative number with up to two decimal places.")
    return int(Decimal(raw) * 100)


def _filters(form):
    f = _defaults() | _active_fields({k: v.strip() for k, v in form.items() if k in FIELDS})
    ranking = f["view"] == "ranking"
    if f["view"] not in COLUMNS or f["subtype"] not in TYPES or f["sort"] not in (RANK_SORT if ranking else SORT):
        raise ValueError("Choose a listed report, contribution type and sort order.")
    if f["book_type"] and f["book_type"] not in BOOKS:
        raise ValueError("Choose a listed contributor type.")
    if _day(f["start_date"]) > _day(f["end_date"]):
        raise ValueError("Start date must be on or before end date.")
    f["dollars_cents"] = _hundredths(f["min_amount"], "Minimum dollars")
    f["basis_points"] = _hundredths(f["min_pct"], "Minimum share")
    f["prior_cents"] = _hundredths(f["prior_min"], "Minimum earlier outside dollars")
    f["prior_points"] = _hundredths(f["prior_pct"], "Minimum earlier outside share")
    if max(f["basis_points"], f["prior_points"]) > 10000:
        raise ValueError("Minimum share must be between 0 and 100%.")
    if ranking and not (f["prior_cents"] or f["prior_points"]):
        raise ValueError("Set at least one sender threshold above zero to identify transfer leads.")
    keys = RECIPIENT + (TRAIL_FIELDS if f["view"] == "trails" else SOURCE + ["shared"])
    if f["view"] == "recipients":
        keys += ["min_amount", "min_pct", "sort"]
    if ranking:
        keys = ["view", "committee_type", "filer_ids", "sort", "prior_min", "prior_pct"]
    f["filters"] = json.dumps({k: f[k] for k in keys if ranking or f[k]}, ensure_ascii=False)
    return f


def export_headers(form):
    return COLUMNS.get(form.get("view", "recipients").strip(), "").split() + CONTEXT + ["filters"]


HEADERS = export_headers({})
META["headers"] = HEADERS


def _row(raw, f):
    row = dict(raw)
    for k, v in row.items():
        if v is None:
            continue
        if k in MONEY:
            row[k] = f"{Decimal(v) / 100:.2f}"
        elif k.endswith("_pct"):
            row[k] = f"{v:.2f}"
    row.update((key, f[key]) for key in CONTEXT)
    row["filters"] = f["filters"]
    return row


def _results(f, limit=None, summary=None):
    focus = _focus(f["focus"])
    with closing(connect_ro()) as conn:
        conn.row_factory = sqlite3.Row
        # Long statewide searches can cover millions of rows. Let SQLite spill
        # temporary sorts and the scoped table to disk instead of retaining them all.
        if _day(f["end_date"]) - _day(f["start_date"]) > timedelta(days=731):
            conn.execute("PRAGMA temp_store = FILE")
        data.prepare(conn, f, focus)
        if summary is not None:
            summary.update(data.overview(conn, f))
            summary.update(
                filters={k: f[k] for k in FIELDS}, view=f["view"], views=VIEWS,
                region=REGIONS.get(f["region"], f["region"]), focus=_label(focus),
                latest=_defaults()["end_date"],
            )
        sql, params = data.query(f)
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        for raw in conn.execute(sql, params):
            yield _row(raw, f)


def report(form, limit):
    f = _filters(form)
    summary = {}
    rows = list(_results(f, limit, summary))
    return export_headers(f), rows, summary


def export_rows(form):
    f = _filters(form)
    names = export_headers(f)
    for row in _results(f):
        yield tuple(row[k] for k in names)


def preview(form, limit):
    f = _filters(form)
    names = export_headers(f)
    return names, [tuple(row[k] for k in names) for row in _results(f, limit)]


def run(form):
    return export_headers(form), list(export_rows(form))
