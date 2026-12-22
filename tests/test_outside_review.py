import csv
import html
import io
import json
import re
import sqlite3

from cfor import common, review_store
from cfor.investigation_dashboard import build_case_data, evidence_csv
from cfor.queries import _outside_review as reviews


RECEIPT = {
    "transaction_id": "80", "original_id": "78", "date": "2024-04-09",
    "filer_id": "12", "recipient": "A & B PAC", "contributor": 'Donor "One" <script>',
    "contributor_id": "10", "contributor_type": "Political Committee",
    "state": "OR", "country": "United States", "location": "Oregon",
    "amount": "250.00", "subtype": "Cash Contribution",
}
TRAIL = {
    **RECEIPT, "start_date": "2024-01-01", "end_date": "2024-12-31",
    "upstream_outside": "3500.00", "upstream_total": "5000.00", "upstream_pct": "70.00",
    "prior_outside": "75.00", "prior_total": "1000.00",
}


def _fields(markup):
    return {key: html.unescape(value) for key, value in re.findall(
        r'<input type="hidden" name="(\w+)" value="([^"]*)"', markup
    )}


def test_review_identity_distinguishes_trail_windows_and_receipts():
    first = _fields(reviews.review_html("trails", TRAIL))
    second = _fields(reviews.review_html("trails", dict(TRAIL, end_date="2024-10-01")))
    direct = _fields(reviews.review_html("receipts", RECEIPT))
    assert len({f["finding_id"] for f in (first, second, direct)}) == 3
    payload = json.loads(first["finding_json"])
    assert payload["transaction_ids"] == "80" and payload["committee_ids"] == "10, 12"
    assert "$3,500.00 of $5,000.00 (70.00%)" in payload["explanation"]
    assert "$75.00 of $1,000.00" in payload["explanation"]
    assert "can include later receipts" in payload["explanation"]
    assert "cannot establish which funds" in payload["explanation"]
    assert json.loads(direct["finding_json"])["observation"]["original_id"] == "78"
    missing = dict(TRAIL, upstream_total=None, upstream_outside=None, upstream_pct=None,
                   prior_total=None, prior_outside=None)
    markup = reviews.review_html("trails", missing)
    assert "no reported breakdown available" in markup and "$0.00" not in markup
    single = dict(RECEIPT, contributor_id=None, contributor=None, state=None, country=None,
                  subtype="In-Kind Contribution", location="Unknown")
    data = json.loads(_fields(reviews.review_html("receipts", single))["finding_json"])
    assert data["committee_ids"] == "12" and "In-Kind Contribution" in data["explanation"]
    assert "Unknown" in data["explanation"]
    assert not reviews.review_html("recipients", {})


def test_save_protected_once_per_request_and_respect_exclusion(web, monkeypatch):
    review_store.create_investigation("Research <test>")
    calls = []

    def connect():
        calls.append(1)
        return review_store.review_connection()

    monkeypatch.setattr(reviews, "review_connection", connect)
    prefix = {"SCRIPT_NAME": "/cfor"}
    with web.app.test_client() as client:
        client.get("/investigations", environ_overrides=prefix)
        markup = reviews.review_html("receipts", RECEIPT)
        assert 'action="/cfor/reviews/save"' in markup
        assert "&lt;script&gt;" in markup and "<script>" not in markup
        assert 'list="outside-cases"' in markup
        assert '<option value="Research &lt;test&gt;">' in markup
        assert "<datalist" not in reviews.review_html("trails", TRAIL)
        assert len(calls) == 1
        form = _fields(markup)
        assert form["source_module"] == "outside_money" and form["csrf_token"]
        form.update(investigation_name="Research <test>", notes="Check the original")
        assert client.post("/reviews/save", data=dict(form, csrf_token="bad")).status_code == 403
        response = client.post("/reviews/save", data=form, environ_overrides=prefix)
        assert response.status_code == 302
        case_url = response.location.split("?")[0]
        client.get("/investigations", environ_overrides=prefix)
        link = reviews.review_html("receipts", RECEIPT)
        assert f'{case_url}#finding-{form["finding_id"]}' in link
        assert "Saved · Research &lt;test&gt;" in link and "<form" not in link
        page = client.get(case_url.removeprefix("/cfor"))
        assert b"Check the original" in page.data and b"Contributor location" in page.data
        assert b"&lt;script&gt;" in page.data and b"<script>" not in page.data
        client.post(f"/reviews/{form['finding_id']}/update", data={
            "investigation_name": "Research <test>", "excluded": "1",
        })
        client.get("/investigations")
        assert "Excluded · Research &lt;test&gt;" in reviews.review_html("receipts", RECEIPT)
        assert "Save to case" in reviews.review_html("trails", TRAIL)


def test_saved_trail_and_direct_receipt_attach_only_one_cash_report():
    with sqlite3.connect(common.DB_PATH) as db:
        db.executescript("""
            CREATE TABLE transactions (
              tran_id TEXT, tran_date_iso TEXT, filed_date_iso TEXT, due_date_iso TEXT,
              filer_id TEXT, filer TEXT, contributor_payee_committee_id TEXT,
              contributor_payee TEXT, transaction_direction TEXT, amount_num REAL,
              subtype TEXT, tran_status TEXT, original_id TEXT);
            INSERT INTO transactions VALUES (
              '80','2024-04-09','2024-04-10',NULL,'12','A & B PAC','10','Donor One',
              'money_in',250,'Cash Contribution','Amended','78');
        """)
    for view, row in (("receipts", RECEIPT), ("trails", TRAIL)):
        form = _fields(reviews.review_html(view, row))
        review_store.save_finding_review(**form, investigation_name="Example",
                                         review_label="follow_up", notes="")
    case = build_case_data(review_store.investigation_key("Example"))
    assert case["active_findings"] == 2 and len(case["transactions"]) == 1
    assert case["received_total"] == 250 and case["sent_total"] == case["total_amount"] == 0
    records = list(csv.DictReader(io.StringIO(evidence_csv(case))))
    assert [r["record_id"] for r in records if r["record_type"] == "transaction"] == ["80"]
    assert any("70.00%" in r["description"] and r["amount"] == "" for r in records)
