from cfor.legal_rules import (
    active_oregon_law_rules,
    citation_links_html,
    deferred_oregon_law_rules,
    load_oregon_law_ruleset,
)


def test_oregon_law_ruleset_is_versioned_cited_and_nonconclusive() -> None:
    ruleset = load_oregon_law_ruleset()

    assert ruleset["version"] == "2026.08-v1"
    assert ruleset["verified_on"] == "2026-08-05"
    assert ruleset["supported_transaction_start"] == "2025-01-01"
    assert ruleset["supported_transaction_end"] == "2026-01-28"
    assert ruleset["legal_conclusion"] is False
    assert len(active_oregon_law_rules()) == 6
    assert len(deferred_oregon_law_rules()) == 7

    for source in ruleset["sources"].values():
        assert source["url"].startswith("https://")
        assert source["publisher"].startswith("Oregon ")

    for rule in active_oregon_law_rules():
        assert rule["required_fields"]
        assert rule["limitations"]
        assert "href=\"https://" in citation_links_html(rule)

    for rule in deferred_oregon_law_rules():
        assert rule["deferred_reason"]
