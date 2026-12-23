"""Query forms keep their own manual inputs and share a separate lookup dialog."""

import re


def test_picker_preserves_module_inputs_and_uses_app_prefix(web):
    client = web.app.test_client()
    # Single, multiple, two parties, and text-only searches use the same picker.
    for module, filters in {
        "committee_activity_patterns": ("committee_id",),
        "committee_statement_history": ("committee_ids", "committee_name"),
        "committee_transfers": ("filer_ids", "other_committee_ids"),
        "contributor_payee_search": ("contributor_payee", "filer_ids"),
        "entity_summary": ("entity",),
        "outside_money?mode=advanced": ("filer_ids", "upstream_id", "contributor"),
    }.items():
        response = client.get(f"/query/{module}", environ_overrides={"SCRIPT_NAME": "/cfor"})
        assert response.status_code == 200
        page = response.text
        for asset in ("org_search.js", "org_search.css"):
            assert f'"/cfor/static/{asset}"' in page
        assert page.count('id="org-dialog"') == 1
        assert page.count('id="org-trigger"') == 1
        form = page.split('id="filters"', 1)[1].split("</form>", 1)[0]
        assert 'data-search-url="/cfor/org-search"' in form
        assert 'name="csrf_token"' in form
        assert 'id="org-query"' not in form
        for field in filters:
            assert len(re.findall(fr'<(?:input|textarea)\b[^>]*name="{field}"', form)) == 1
