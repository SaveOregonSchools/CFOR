"""Save one reported receipt. Upstream totals remain context in case evidence."""

from __future__ import annotations

from decimal import Decimal

from flask import request, url_for

from cfor.access.web import state_id
from cfor.common import html_escape
from cfor.review_store import (
    investigation_key, review_action_html, review_connection, stable_finding_id,
)


def _money(value):
    return f"${Decimal(str(value)):,.2f}"


def _composition(outside, total, pct=None):
    if outside in (None, "") or total in (None, ""):
        return "no reported breakdown available"
    share = f" ({pct}%)" if pct not in (None, "") else ""
    return f"{_money(outside)} of {_money(total)}{share} from outside Oregon"


def _payload(view, row):
    trail = view == "trails"
    ids = [str(row[k]) for k in ("contributor_id", "filer_id") if row.get(k)]
    contributor = row.get("contributor") or "an unidentified contributor"
    subtype = "Cash Contribution" if trail else row["subtype"]
    summary = (
        f"{row['recipient']} reported {_money(row['amount'])} from {contributor} "
        f"on {row['date']} ({subtype})."
    )
    if trail:
        period = _composition(row["upstream_outside"], row["upstream_total"], row["upstream_pct"])
        earlier = _composition(row["prior_outside"], row["prior_total"])
        summary += (
            f" Contributing committee’s cash receipts, {row['start_date']} "
            f"through {row['end_date']} · {period}. This period can include later receipts."
            f" Receipts in this period before the transfer date · {earlier}."
            " These figures cannot establish which funds financed the transfer."
        )
        check = "Review the contributing committee’s dated receipts and compare both transfer filings."
    else:
        place = ", ".join(str(row[k]) for k in ("state", "country") if row.get(k))
        summary += f" Contributor location · {row['location']}" + (f" ({place})." if place else ".")
        check = "Check the original filing. A reported address alone cannot establish the ultimate funding source."
    return {
        "pattern_type": "Committee funding trail" if trail else "Contribution by location",
        "first_date": row["start_date"] if trail else row["date"],
        "last_date": row["end_date"] if trail else row["date"],
        "committee_ids": ", ".join(dict.fromkeys(ids)),
        "transaction_ids": str(row["transaction_id"]),
        "explanation": summary,
        "next_check": check,
        "review_method": "outside-money-" + view,
        "observation": row,
    }


def _workspace():
    """One lookup per rendered page. Never share saved cases across requests."""
    if not state_id():
        return {}, ""
    key = "cfor.outside_reviews"
    if key not in request.environ:
        with review_connection() as conn:
            saved = {
                fid: (name, excluded) for fid, name, excluded in conn.execute(
                    "SELECT finding_id, investigation_name, excluded "
                    "FROM finding_reviews WHERE source_module='outside_money'"
                )
            }
            options = "".join(
                f'<option value="{html_escape(name)}"></option>'
                for (name,) in conn.execute("SELECT name FROM investigations ORDER BY name COLLATE NOCASE")
            )
        request.environ[key] = saved, options
    return request.environ[key]


def review_html(view: str, row: dict) -> str:
    if view not in {"receipts", "trails"}:
        return ""
    payload = _payload(view, row)
    saved, options = _workspace()
    if saved:
        fid = stable_finding_id("outside_money", payload)
        if fid in saved:
            name, excluded = saved[fid]
            href = url_for("investigation_case", key=investigation_key(name), _anchor=f"finding-{fid}")
            status = "Excluded" if excluded else "Saved"
            return f'<a href="{html_escape(href)}">{status} · {html_escape(name)}</a>'
    _, form = review_action_html(
        "outside_money", payload, case_list_id="outside-cases" if options else ""
    )
    if options and not request.environ.get("cfor.outside_case_list"):
        request.environ["cfor.outside_case_list"] = True
        form += f'<datalist id="outside-cases">{options}</datalist>'
    return f'<details class="outside-review"><summary>Save to case</summary>{form}</details>'
