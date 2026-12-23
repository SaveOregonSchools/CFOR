"""Shared committee picker and its authenticated form endpoint."""

import sqlite3
from contextlib import closing

import pytest

from cfor import common

URL = "/org-search"


@pytest.fixture
def browser(web):
    with closing(sqlite3.connect(common.DB_PATH)) as conn, conn:
        conn.executescript("""
            CREATE TABLE filers(filer_id TEXT, filer TEXT, last_tran_date TEXT);
            INSERT INTO filers VALUES
                ('20','Youth & Families', '2020-01-01'),
                ('20','Unidos PAC', '2025-01-02'),
                ('201','Unidos PAC', '2024-06-01'),
                ('301','Friends of Hall <Co>', '2025-01-01');
            CREATE TABLE committee_statements(
                committee_id TEXT, committee_name TEXT, committee_type TEXT,
                status TEXT, effective_at TEXT
            );
            INSERT INTO committee_statements VALUES
                ('20','Earlier Name','CC','Approved','2019-01-02'),
                ('20','Unidos PAC','PAC','Approved','2024-01-01'),
                ('20','Proposed Change','CPC','Pending','2026-01-02'),
                ('7','Friends of José','CC','Approved','2024-04-01');
            CREATE TABLE committee_money_edges (
                source_committee_id TEXT, source_committee_name TEXT,
                target_committee_id TEXT, target_committee_name TEXT,
                transaction_date TEXT, reporter_role TEXT
            );
            INSERT INTO committee_money_edges VALUES
                ('20','Mistaken identity (20)','5','Some Group','2026-01-01','target'),
                ('7','Other Group','9','Local Coalition (9)','2025-05-01','source'),
                ('19','New Group (19)','20','Unidos','2025-06-01','target');
        """)
        conn.executemany("INSERT INTO filers VALUES (?, ?, NULL)",
                         [(str(n), f"League {n}") for n in range(401, 414)])
    return web.app.test_client()


def test_matches_former_names_under_the_same_id_without_merging_namesakes(browser):
    page = browser.post(URL, data={"query": "YOUTH and Fam"})
    assert page.status_code == 200 and page.cache_control.no_store
    assert page.json == {"results": [{"id": "20", "name": "Unidos PAC", "type": "PAC", "last": "2025-01-02",
                                      "alias": "Youth & Families", "source": "filer"}], "more": False}
    assert browser.post(URL, data={"query": "earlier"}).json["results"][0]["alias"] == "Earlier Name"
    namesakes = browser.post(URL, data={"query": "pac unidos"}).json["results"]
    assert [hit["id"] for hit in namesakes] == ["20", "201"]
    assert all("alias" not in hit for hit in namesakes)
    for query in ("Mistaken identity", "Proposed Change", "%_", "x"):
        assert browser.post(URL, data={"query": query}).json["results"] == []


def test_id_priority_statement_and_counterparty_only_sources(browser):
    matches = browser.post(URL, data={"query": "20"}).json["results"]
    assert [hit["id"] for hit in matches] == ["20", "201"]
    assert browser.post(URL, data={"query": "Jose"}).json["results"][0]["id"] == "7"
    response = browser.post(URL, data={"ids": "9, 7, 9999, 19, 7, 301"})
    assert response.json["results"] == [
        {"id": "9", "name": "Local Coalition", "source": "transfer", "last": "2025-05-01"},
        {"id": "7", "name": "Friends of José", "source": "statement", "type": "CC", "last": "2024-04-01"},
        {"id": "19", "name": "New Group", "source": "transfer", "last": "2025-06-01"},
        {"id": "301", "name": "Friends of Hall <Co>", "source": "filer", "last": "2025-01-01"},
    ]


def test_bounded_results_and_inputs(browser):
    page = browser.post(URL, data={"query": "league"}).json
    assert len(page["results"]) == 12 and page["more"]
    for form in ({}, {"query": "a" * 121}, {"query": "xx", "ids": "1"}, {"query": "xx", "sql": ""},
                 {"ids": "1,abc"}, {"ids": "1," * 100 + "2"}):
        assert browser.post(URL, data=form).status_code == 400


def test_snapshot_change_replaces_cache_and_missing_data_is_safe(web):
    browser = web.app.test_client()
    unavailable = browser.post(URL, data={"query": "old"})
    assert unavailable.status_code == 503 and not common.DB_PATH.exists()
    assert str(common.DB_PATH) not in unavailable.text
    with closing(sqlite3.connect(common.DB_PATH)) as conn:
        conn.executescript("CREATE TABLE filers(filer_id, filer); INSERT INTO filers VALUES ('1', 'Old');")
    assert browser.post(URL, data={"query": "old"}).json["results"][0]["id"] == "1"
    replacement = common.DB_PATH.with_suffix(".new")
    with closing(sqlite3.connect(replacement)) as conn:
        conn.executescript("CREATE TABLE filers(filer_id, filer); INSERT INTO filers VALUES ('2', 'New');")
    replacement.replace(common.DB_PATH)
    assert browser.post(URL, data={"query": "old"}).json["results"] == []
    assert browser.post(URL, data={"ids": "2"}).json["results"][0]["name"] == "New"


def test_post_and_csrf_required(web):
    browser = web.create_app().test_client()
    assert browser.get(URL).status_code == 405
    assert browser.get("/investigations").status_code == 200
    assert browser.post(URL, data={"query": "friends"}).status_code == 403
    with browser.session_transaction() as state:
        form = dict(query="friends", csrf_token=state["csrf"])
    assert browser.post(URL, data=form, headers={"Origin": "https://example.org"}).status_code == 403
    assert browser.post(URL + "?query=shadow", data=form).status_code == 400
