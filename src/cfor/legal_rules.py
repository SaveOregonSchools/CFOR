"""Validated metadata and citation helpers for Oregon-law review rules."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from cfor.common import html_escape


RULESET_PATH = Path(__file__).resolve().parent / "rules" / "oregon_law_review_v1.json"
ALLOWED_RULE_STATUS = {"active", "deferred"}
ALLOWED_RESULT_STATES = {
    "appears_consistent",
    "potential_issue",
    "additional_facts_needed",
    "cannot_evaluate",
    "not_applicable",
}


@lru_cache(maxsize=1)
def load_oregon_law_ruleset() -> dict:
    data = json.loads(RULESET_PATH.read_text(encoding="utf-8"))
    required = {
        "ruleset_id",
        "version",
        "title",
        "verified_on",
        "supported_transaction_start",
        "supported_transaction_end",
        "legal_conclusion",
        "result_states",
        "disclaimer",
        "sources",
        "rules",
    }
    missing = required - set(data)
    if missing:
        raise ValueError(
            "Oregon law ruleset is missing: " + ", ".join(sorted(missing))
        )
    if data["legal_conclusion"] is not False:
        raise ValueError("Oregon law review rules may not claim legal conclusions.")
    if set(data["result_states"]) != ALLOWED_RESULT_STATES:
        raise ValueError("Oregon law ruleset result states do not match the engine.")
    if data["supported_transaction_start"] > data["supported_transaction_end"]:
        raise ValueError("Oregon law ruleset supported dates are reversed.")

    source_ids = set(data["sources"])
    for source_id, source in data["sources"].items():
        if not source_id or not all(
            source.get(field) for field in ("title", "url", "publisher", "verified_on")
        ):
            raise ValueError(f"Oregon law source {source_id!r} is incomplete.")
        if not str(source["url"]).startswith("https://"):
            raise ValueError(f"Oregon law source {source_id!r} must use HTTPS.")

    rule_ids = []
    for rule in data["rules"]:
        rule_id = rule.get("rule_id")
        rule_ids.append(rule_id)
        if not rule_id or not rule.get("name"):
            raise ValueError("Every Oregon law rule needs an ID and name.")
        if rule.get("status") not in ALLOWED_RULE_STATUS:
            raise ValueError(f"Oregon law rule {rule_id!r} has an invalid status.")
        citations = rule.get("citations") or []
        if not citations:
            raise ValueError(f"Oregon law rule {rule_id!r} has no citation.")
        unknown_sources = {
            citation.get("source_id") for citation in citations
        } - source_ids
        if unknown_sources:
            raise ValueError(
                f"Oregon law rule {rule_id!r} cites unknown source(s): "
                + ", ".join(sorted(unknown_sources))
            )
        if rule["status"] == "active":
            for field in (
                "run_in_all",
                "observation_level",
                "default_severity",
                "required_fields",
                "limitations",
            ):
                if field not in rule:
                    raise ValueError(
                        f"Active Oregon law rule {rule_id!r} is missing {field}."
                    )
        elif not rule.get("deferred_reason"):
            raise ValueError(
                f"Deferred Oregon law rule {rule_id!r} needs a reason."
            )
    if len(rule_ids) != len(set(rule_ids)):
        raise ValueError("Oregon law rule IDs must be unique.")
    return data


def oregon_law_rule(rule_id: str) -> dict:
    for rule in load_oregon_law_ruleset()["rules"]:
        if rule["rule_id"] == rule_id:
            return rule
    raise KeyError(rule_id)


def active_oregon_law_rules(*, run_in_all: bool | None = None) -> list[dict]:
    rules = [
        rule
        for rule in load_oregon_law_ruleset()["rules"]
        if rule["status"] == "active"
    ]
    if run_in_all is not None:
        rules = [rule for rule in rules if bool(rule["run_in_all"]) is run_in_all]
    return rules


def deferred_oregon_law_rules() -> list[dict]:
    return [
        rule
        for rule in load_oregon_law_ruleset()["rules"]
        if rule["status"] == "deferred"
    ]


def citation_text(rule: dict) -> str:
    return "; ".join(citation["pinpoint"] for citation in rule["citations"])


def citation_links_html(rule: dict) -> str:
    ruleset = load_oregon_law_ruleset()
    links = []
    for citation in rule["citations"]:
        source = ruleset["sources"][citation["source_id"]]
        links.append(
            f'<a href="{html_escape(source["url"])}" '
            f'title="{html_escape(source["title"])}">'
            f'{html_escape(citation["pinpoint"])}</a>'
        )
    return "; ".join(links)
