import html
import re
import sqlite3

import pytest

from cfor import common
from cfor.review_store import review_action_html


def _check_post_forms(client, response):
    """A signed-in test client supplies tokens, so also check the rendered forms."""
    with client.session_transaction() as session:
        field = f'name="csrf_token" value="{session["csrf"]}"'
    forms = re.findall(r'<form\b[^>]*method="post"[^>]*>(.*?)</form>',
                       response.get_data(as_text=True), re.DOTALL)
    assert forms
    for form in forms:
        assert form.count('name="csrf_token"') == 1 and field in form


@pytest.fixture(autouse=True)
def campaign_db(monkeypatch, tmp_path):
    db_path = tmp_path / "oregon_cf.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE transactions (tran_date_iso TEXT)")
        conn.execute("INSERT INTO transactions VALUES ('2026-01-28')")

    monkeypatch.setattr(common, "DB_PATH", db_path)


def test_home_lists_modules_and_data_details(web) -> None:
    response = web.app.test_client().get("/")

    assert response.status_code == 200
    assert b"Oregon Campaign Finance" in response.data
    assert b"Available Query Modules" in response.data
    assert b"Transaction Search" in response.data
    assert b'href="/query/transactions_search"' in response.data
    assert b"About the data" in response.data
    assert b"Public Records Request" in response.data
    assert b"January 28, 2026" in response.data
    assert b"Committee Statement History" in response.data
    assert b'href="/query/committee_statement_history"' in response.data
    assert b'href="/query/committee_reconciliation"' in response.data
    for key in ("contribution_clusters", "spending_review", "rapid_transfers"):
        assert f'href="/query/{key}"'.encode() in response.data
    assert response.data.count(b'class="module-button"') == len(web.REGISTRY)
    assert b"Open Investigation Dashboard" in response.data
    assert b'class="home-overview"' in response.data
    assert b'aria-label="Home"' not in response.data
    assert web.DEFAULT_PORT == 5180


def test_query_page_has_branding_footer_and_no_data_details(web) -> None:
    response = web.app.test_client().get("/query/transactions_search")

    assert response.status_code == 200
    assert response.request.path == "/query/transactions_search"
    assert b'aria-label="Home"' in response.data
    assert b"/static/save-oregon-schools-logo.png" in response.data
    assert b"Save Oregon Schools, LLC" in response.data
    assert b"www.saveoregonschools.com" in response.data
    assert b"AGPLv3 license" in response.data
    assert b"Trademark notice" in response.data
    assert b"About the data" not in response.data
    assert b'action="/query/transactions_search"' in response.data
    assert b"Refresh Queries" not in response.data
    assert b'id="module-help-button"' in response.data
    assert b'aria-haspopup="dialog"' in response.data
    assert b'id="module-help-dialog"' in response.data
    assert b"How it works" in response.data
    assert b"What it can help you find" in response.data
    assert b"Examples to try" in response.data
    assert b"Tips and limitations" in response.data
    assert response.data.count(b'class="help-example"') >= 2
    assert b'name="record_scope"' in response.data
    assert b'Complete, non-deleted records (default)' in response.data
    assert b'Include non-complete records' in response.data
    assert b'Include all records, including deleted' in response.data

    html = response.get_data(as_text=True)
    assert html.index('class="home-link"') < html.index('class="brand-link"')
    assert html.index('class="brand-link"') < html.index('<h1 class="page-heading">')

    filer_lookup = web.app.test_client().get("/query/filer_lookup")
    assert b'name="record_scope"' not in filer_lookup.data


def test_amended_chain_page_defaults_to_all_history(web) -> None:
    response = web.app.test_client().get("/query/amended_transaction_chains")
    assert response.status_code == 200
    assert b'value="all" selected' in response.data
    assert b'Include all records, including deleted (default for this module)' in response.data


def test_every_query_module_has_complete_tailored_help(web) -> None:
    from cfor.module_help import MODULE_HELP, validate_module_help

    web.ensure_registry()
    validate_module_help(web.REGISTRY)
    assert set(web.REGISTRY) == set(MODULE_HELP)

    client = web.app.test_client()
    for key, module in web.REGISTRY.items():
        response = client.get(f"/query/{key}")
        assert response.status_code == 200
        _check_post_forms(client, response)
        assert b'id="module-help-button"' in response.data
        assert b'id="module-help-dialog"' in response.data
        assert response.data.count(b'class="help-example"') >= 2
        assert html.escape(module.META["name"]) in response.get_data(as_text=True)


def test_select_redirects_to_bookmarkable_query_url(web) -> None:
    response = web.app.test_client().post(
        "/select",
        data={"qkey": "filer_lookup"},
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.location.endswith("/query/filer_lookup")


def test_query_runs_on_its_own_url(web) -> None:
    response = web.app.test_client().post(
        "/query/filer_lookup",
        data={"qkey": "filer_lookup", "filer_name": "", "_limit": "10"},
    )

    assert response.status_code == 200
    assert response.request.path == "/query/filer_lookup"
    assert b"Filer Lookup by Name" in response.data
    assert b"Preview contains <b>0</b> rows" in response.data


def test_ask_database_displays_sql_above_a_data_only_table(web) -> None:
    client = web.app.test_client()
    response = client.post(
        "/query/ask_database",
        data={
            "qkey": "ask_database",
            "sql_mode": "manual",
            "manual_sql": (
                "SELECT t.tran_date_iso AS transaction_date "
                "FROM transactions AS t LIMIT 10"
            ),
            "_limit": "10",
        },
    )

    assert response.status_code == 200
    assert b"Generated SQL" in response.data
    _check_post_forms(client, response)
    assert b'class="sql-box"' in response.data
    assert b"Validated" in response.data
    assert b"<th>transaction_date</th>" in response.data
    assert b"<th>generated_sql</th>" not in response.data
    assert b"<th>sql_status</th>" not in response.data


def test_legacy_run_redirects_post_to_query_url(web) -> None:
    response = web.app.test_client().post(
        "/run",
        data={"qkey": "filer_lookup", "filer_name": "", "_limit": "10"},
        follow_redirects=False,
    )

    assert response.status_code == 307
    assert response.location.endswith("/query/filer_lookup")


def test_unknown_query_redirects_home(web) -> None:
    response = web.app.test_client().get("/query/not-a-module", follow_redirects=False)

    assert response.status_code == 302
    assert response.location.endswith("/")


def test_logo_asset_is_served(web) -> None:
    response = web.app.test_client().get("/static/save-oregon-schools-logo.png")

    assert response.status_code == 200
    assert response.mimetype == "image/png"


def test_review_route_saves_finding_and_redirects_to_case(web) -> None:
    payload = {
        "pattern_type": "Return flow",
        "first_date": "2026-01-01",
        "last_date": "2026-02-01",
        "committee_ids": "1, 2",
        "transaction_ids": "100, 101",
        "explanation": "Committee A sent money to B and later received money back.",
    }
    finding_id, _ = review_action_html("investigation_patterns", payload)
    import json

    client = web.app.test_client()
    response = client.post(
        "/reviews/save",
        data={
            "finding_id": finding_id,
            "source_module": "investigation_patterns",
            "finding_json": json.dumps(payload),
            "investigation_name": "Example review",
            "review_label": "follow_up",
            "notes": "Check the original reports.",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert response.request.path.startswith("/investigations/")
    _check_post_forms(client, response)
    assert b"Investigation Dashboard" in response.data
    assert b"Example review" in response.data
    assert b"follow_up" in response.data


def test_case_dashboard_create_update_and_export(web) -> None:
    client = web.app.test_client()
    dashboard = client.get("/investigations")
    assert dashboard.status_code == 200
    _check_post_forms(client, dashboard)
    assert b"Detector feedback" in dashboard.data

    created = client.post(
        "/investigations/create",
        data={"name": "Export test", "summary": "Check selected activity."},
        follow_redirects=True,
    )
    assert created.status_code == 200
    assert b"Export test" in created.data
    case_path = created.request.path

    report = client.get(case_path + "/report")
    assert report.status_code == 200
    assert b"CFOR Evidence Report" in report.data
    assert b"not legal conclusions" in report.data

    evidence = client.get(case_path + "/evidence.csv")
    assert evidence.status_code == 200
    assert evidence.mimetype == "text/csv"
    assert b"record_type,record_id,date" in evidence.data
