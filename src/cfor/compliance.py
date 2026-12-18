"""Versioned metadata for observational reporting-review rules."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path


RULESET_PATH = (
    Path(__file__).resolve().parent
    / "rules"
    / "reporting_observations_v2.json"
)


@lru_cache(maxsize=1)
def load_reporting_ruleset() -> dict:
    data = json.loads(RULESET_PATH.read_text(encoding="utf-8"))
    required = {
        "ruleset_id", "version", "effective_as_of", "legal_conclusion",
        "disclaimer", "rules",
    }
    missing = required - set(data)
    if missing:
        raise ValueError(f"Reporting ruleset is missing: {', '.join(sorted(missing))}")
    if data["legal_conclusion"] is not False:
        raise ValueError("Observational reporting rules must not claim legal conclusions.")
    ids = [rule.get("rule_id") for rule in data["rules"]]
    if len(ids) != len(set(ids)) or any(not value for value in ids):
        raise ValueError("Reporting rule IDs must be present and unique.")
    return data


def reporting_rule(rule_id: str) -> dict:
    for rule in load_reporting_ruleset()["rules"]:
        if rule["rule_id"] == rule_id:
            return rule
    raise KeyError(rule_id)
