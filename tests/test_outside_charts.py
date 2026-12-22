"""The chart buttons must open the receipts used in each plotted total."""

import json

from cfor.queries import outside_money
from cfor.queries._outside_data import STATES


def _render(web, states, months):
    links = []

    def drill(label, changes, css):
        links.append(changes)
        return label

    template = web.app.jinja_env.get_template("_outside_charts.html")
    html = template.render(outside=dict(states=states, months=months), drill=drill)
    return html, links


def test_tile_map_offers_every_supported_location_and_scales_outside_oregon(web):
    states = {code: dict(count=1, cents=110) for code in STATES}
    states["OR"] = dict(count=100, cents=2_000_000)
    states["WA"] = dict(count=10, cents=100_043)
    html, links = _render(web, states, [])
    assert sorted(link["state"] for link in links) == sorted(STATES)
    assert 'aria-label="WA · $1,000.43 · 10 receipts" checked' in html
    assert 'om-level-5" title="WA' in html
    assert 'om-home" title="OR' in html
    html, links = _render(web, {"OR": states["OR"]}, [])
    assert links == [{"view": "receipts", "state": "OR"}]
    assert 'aria-label="OR · $20,000.00 · 100 receipts" checked' in html


def test_timeline_keeps_sparse_months_and_opens_the_whole_reported_mix(web):
    months = [
        dict(month="2025-12", count=2, total=400, outside=100, unknown=300),
        dict(month="2026-02", count=1, total=150, outside=150, unknown=0),
    ]
    html, links = _render(web, {}, months)
    assert "om-map-title" not in html
    assert "$1.00 outside Oregon · $0.00 Oregon · $3.00 unknown" in html
    assert [link["month"] for link in links] == ["2025-12", "2026-02"]
    result = outside_money.navigate(dict(
        start_date="2025-12-15", end_date="2026-02-08", filer_ids="51",
        region="CA", contributor="Organization", book_type="Other", focus="selected",
        drill=json.dumps(links[0]),
    ))
    assert result["start_date"] == "2025-12-15" and result["end_date"] == "2025-12-31"
    assert result["view"] == "receipts" and result["filer_ids"] == "51"
    assert result["region"] == "all"
    assert not any(result.get(k) for k in ("contributor", "book_type", "focus"))
