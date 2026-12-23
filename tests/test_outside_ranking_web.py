"""Follow the actual buttons and hidden scope from a ranking through to evidence."""

import csv
import html
import io
import json
import re

import pytest

from test_outside_money import load, tx
from test_outside_rank import register

URL = "/query/outside_money"


@pytest.fixture
def browser(web):
    load(
        tx(1, 30000, "WA", filer="20", day="2024-01-01"),
        tx(2, 500, "OR", filer="11", sender="20", day="2024-01-02"),
        tx(3, 200, "OR", filer="11", sender="21"),
        tx(4, 100, "NY"),
        tx(5, 150, None),
        tx(6, 20, "DE", filer="12"),
        tx(7, 20000, "CA", filer="20"),
    )
    register("10", "11", "12")
    return web.app.test_client()


def fields(page, marker):
    block = page.text.split(marker, 1)[1].split("</form>", 1)[0]
    return {k: html.unescape(v) for k, v in re.findall(
        r'<input type="hidden" name="([^"]+)" value="([^"]*)"', block
    ) if k != "csrf_token"}


def follow(client, page, view, marker='id="om-navigate"'):
    changes = next(raw for raw in re.findall(r"""name="drill"[^>]*value='([^']+)'""", page.text)
                   if json.loads(raw).get("view") == view)
    result = client.post(URL, data=dict(fields(page, marker), drill=changes))
    assert result.status_code == 200 and 'role="alert"' not in result.text
    return result


def test_default_and_export_preserve_ranking_and_direct_denominator(browser):
    page = browser.get(URL + "?view=receipts&committee_type=CC")
    assert "PACs ranked by outside dollars" in page.text and "2 of 3" in page.text
    assert "40.00%" in page.text and "$150.00 unknown" in page.text
    assert "om-map-title" not in page.text and 'name="upstream_id" inputmode=' not in page.text
    report = fields(page, 'id="om-navigate"')
    short = browser.post(URL, data=dict(report, _limit="1"))
    assert "Showing 1 of 2" in short.text and "Show all" in short.text
    exported = browser.post("/export", data=fields(short, 'id="om-navigate"'))
    first, second = csv.DictReader(io.StringIO(exported.text))
    assert first["outside"] == "100.00" and first["rank"] == "1" and second["rank"] == "2"
    assert json.loads(first["filters"])["committee_type"] == "PAC"
    receipt = follow(browser, short, "receipts")
    assert "#4 ↗" in receipt.text and "#5 ↗" not in receipt.text and "Save to case" in receipt.text
    assert "Direct outside receipts" in receipt.text and "Back to ranking" in receipt.text


def test_transfer_only_pac_then_earlier_receipts_then_same_ranking(browser):
    page = browser.get(URL)
    data = fields(page, 'id="om-navigate"')
    links = browser.post(URL, data=dict(data, prior_min="15000", drill='{"sort":"linked"}'))
    assert "1 of 3" in links.text and "$15,000 and 25%" in links.text
    assert "Committee 11" in links.text and "Committee 10" not in links.text
    transfer = follow(browser, links, "trails")
    assert "$500.00" in transfer.text and "#2 ↗" in transfer.text and "#3 ↗" not in transfer.text
    # The case-saving payload also records the full period. Check the visible
    # sender column independently of that hidden evidence.
    sender_column = transfer.text.split("<tbody>", 1)[1].split("</td>")[3]
    assert "$30,000.00" in sender_column and "$50,000.00" not in sender_column
    sender = follow(browser, transfer, "receipts", 'id="filters"')
    assert "#1 ↗" in sender.text and "#7 ↗" not in sender.text
    back = fields(sender, 'class="om-back"')
    assert back["end_date"] == "2024-01-10" and back["prior_min"] == "15000"
    restored = browser.post(URL, data=back)
    assert "PACs ranked by transfer leads" in restored.text and "$500.00" in restored.text


def test_mode_switch_keeps_committee_and_dates_without_invisible_constraints(browser):
    page = browser.get(URL + "?mode=advanced")
    assert "Try Measure 118" in page.text
    simple = browser.post(URL, data=dict(
        mode="simple", view="sources", filer_ids="10", committee_type="", contributor="ignored",
        start_date="2024-01-05", end_date="2024-01-11", subtype="In-Kind Contribution",
    ))
    scope = fields(simple, 'id="om-navigate"')
    assert scope["committee_type"] == "" and scope["contributor"] == ""
    assert scope["subtype"] == "Cash Contribution" and scope["start_date"] == "2024-01-05"
    assert scope["filer_ids"] == "10"
    advanced = browser.post(URL, data=dict(scope, mode="advanced"))
    assert 'value="10"' in advanced.text and 'value="2024-01-05"' in advanced.text
    assert "om-map-title" in advanced.text and "Try Measure 118" in advanced.text
    empty = browser.post(URL, data=dict(scope, filer_ids="999"))
    assert "No matching committees" in empty.text


def test_invalid_transfer_screen_cannot_export_all_transfers(browser):
    data = dict(qkey="outside_money", view="ranking", prior_min="0", prior_pct="0")
    response = browser.post("/export", data=data)
    assert response.status_code == 400 and "threshold above zero" in response.text
    assert "Content-Disposition" not in response.headers
