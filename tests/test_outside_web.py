"""Published report, follow-up filters and CSV must represent the same campaign records."""

import csv
import html
import io
import json
import re
import sqlite3
from contextlib import closing

import pytest

from cfor import common
from cfor.queries import outside_money as module

URL = "/query/outside_money"
BASE = {"qkey": "outside_money", "start_date": "2024-01-01", "end_date": "2024-12-31"}


@pytest.fixture
def browser(web):
    with closing(sqlite3.connect(common.DB_PATH)) as db, db:
        db.executescript("""
            CREATE TABLE transactions (
                tran_id TEXT, original_id TEXT, tran_date_iso TEXT, filed_date_iso TEXT,
                filer_id TEXT, filer TEXT, filer_norm TEXT, contributor_payee_committee_id TEXT,
                contributor_payee TEXT, book_type TEXT, city TEXT, state TEXT,
                source_country TEXT, is_misc_transaction INTEGER, amount_num REAL,
                subtype TEXT, tran_status TEXT, source_filename TEXT, source_line_number INTEGER
            );
        """)
        for num, day, who, sender, donor, state, money in (
            ("1", "01", "22517", "", "ABC <script> & Co.", "NY", 90),
            ("2", "01", "22517", "", "Oregon", "OR", 10),
            ("3", "02", "23800", "22517", "Committee", "OR", 45),
            ("4", "02", "23800", "", "ABC <script> & Co.", "NY", 70),
            ("5", "04", "23799", "", "ABC <script> & Co.", "NY", 20),
            ("6", "05", "23800", "", "Donor", "CA", 15),
            ("7", "05", "23800", "", "Undisclosed", "", 5),
            ("8", "07", "22517", "", "Donor", "CA", 25),
            ("9", "08", "23800", "22517", "Committee", "OR", 5),
        ):
            db.execute("""
                INSERT INTO transactions VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Business Entity', 'Example', ?,
                    'United States', 0, ?, 'Cash Contribution','Original','extract.csv', ?
                )""", (num, num, "2024-01-" + day, "2024-01-09", who, "Filer " + who,
                        "filer " + who, sender, donor, state, money, int(num) + 1))
    return web.app.test_client()


def test_example_rank_order_and_exact_source_drill(browser):
    example = browser.post(URL, data={"example": "118", "filer_ids": "22517", "view": "trails"})
    assert "Measure 118 example" in example.text
    assert 'value="23800, 23799"' in example.text
    assert "Filer 22517" not in example.text
    sources = browser.post(URL, data=dict(BASE, filer_ids="23799,23800", view="sources", shared="1"))
    assert "ABC &lt;script&gt; &amp; Co." in sources.text and "ABC <script>" not in sources.text
    assert "2 recipients" in sources.text and "$90.00" in sources.text
    assert sources.text.count("<tbody>") == 1
    body = sources.text.split("<tbody>")[1].split("</tbody>")[0]
    assert body.count("<tr>") == 1
    buttons = re.findall(r'name="drill" value=\'([^\']+)\'', body)
    assert len(buttons) == 2
    for changes in buttons:
        delta = json.loads(changes)
        page = browser.post(URL, data=dict(BASE, view="sources", shared="1", filer_ids="23799,23800",
                                           drill=changes))
        assert page.status_code == 200 and 'role="alert"' not in page.text
        assert 'value="23799,23800"' in page.text and "Filer 22517" not in page.text
        assert "ABC <script>" not in page.text
        if delta["view"] == "receipts":
            assert page.text.count("Save to case") == 2
            assert "#4 ↗" in page.text and "#5 ↗" in page.text
            assert "#6 ↗" not in page.text
        else:
            assert "50.00%" in page.text and "100.00%" in page.text


def test_trail_earlier_filters_dont_include_later_contributions(browser):
    args = dict(BASE, view="trails", prior_min="100", prior_pct="92", filer_ids="23800")
    report = browser.post(URL, data=args)
    assert "1 transfer · 1 sending committee · $5.00" in report.text
    assert "#9 ↗" in report.text and "#3 ↗" not in report.text
    check = report.text.split('action="/query/committee_reconciliation">')[1].split("</form>")[0]
    assert 'name="committee_id" value="22517"' in check and 'name="csrf_token"' in check
    assert 'name="start_date" value="2024-01-08"' in check
    assert 'name="end_date" value="2024-01-08"' in check
    assert "Save to case" in report.text
    data = browser.post("/export", data=args)
    [row] = csv.DictReader(io.StringIO(data.text))
    assert row["prior_outside"] == "115.00" and row["prior_total"] == "125.00"
    assert row["source_filename"] == "extract.csv" and row["source_line_number"] == "10"
    assert json.loads(row["filters"])["prior_pct"] == "92"
    none = browser.post(URL, data=dict(args, prior_pct="92.01"))
    assert "No matching records" in none.text
    sender = module.navigate(dict(args, drill=json.dumps({"view": "receipts", "sender": "22517",
                                                         "end_date": "2024-01-07"})))
    assert sender["filer_ids"] == "22517" and sender["region"] == "all"
    assert "prior_pct" not in sender


@pytest.mark.parametrize("view", module.VIEWS)
def test_preview_limit_never_changes_export_or_overview(browser, view):
    args = dict(BASE, view=view, _limit="1")
    page = browser.post(URL, data=args)
    assert page.status_code == 200 and 'role="alert"' not in page.text
    assert "Preview contains <b>1</b> row" in page.text
    if view != "trails":
        assert "$285.00" in page.text
    response = browser.post("/export", data=dict(args, view=" " + view + " "))
    assert response.mimetype == "text/csv"
    headers, *rows = csv.reader(io.StringIO(response.text))
    assert headers == module.export_headers(args)
    assert all(len(row) == len(headers) for row in rows)
    assert len(rows) == (1 if view == "timeline" else 5 if view == "receipts" else
                         3 if view == "recipients" else 2)
    if len(rows) > 1:
        assert "More rows available in CSV" in page.text
    if view == "receipts":
        assert all(json.loads(row[-1])["region"] == "outside" for row in rows)
        assert page.text.count('class="review-form"') == 1


@pytest.mark.parametrize("invalid", [
    {"view": "unlisted"}, {"region": "ZZ"}, {"min_pct": "100.01"}, {"min_amount": "-1"},
    {"start_date": "2024-02-30"}, {"filer_ids": "10 OR 1"}, {"end_date": ""},
    {"focus": '[["unknown", "x"]]'}, {"committee_type": "CC"}, {"view": "trails", "prior_pct": "101"},
])
def test_export_rejects_unreproducible_filters(browser, invalid):
    response = browser.post("/export", data={**BASE, **invalid})
    assert response.status_code == 400 and 'role="alert"' in response.text
    assert "Content-Disposition" not in response.headers


def test_drill_includes_only_allowed_fields(browser):
    bad = browser.post(URL, data=dict(BASE, drill='{"qkey":"ask_database"}'))
    assert 'role="alert"' in bad.text and "Choose a result" in bad.text
    clean = browser.post(URL, data=dict(BASE, contributor='"><script>'))
    assert "No matching records" in clean.text
    assert '"><script>' not in clean.text
    assert html.escape('"><script>') in clean.text or '&#34;&gt;&lt;script&gt;' in clean.text
