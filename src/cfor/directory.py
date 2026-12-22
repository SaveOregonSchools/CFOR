"""Presentation order and short descriptions for the module directory."""

SECTIONS = {
    "search": ("Search records", {
        "transactions_search": ("transactions", "Filter transactions by filer, contributor, date, amount or location."),
        "filer_lookup": ("filer", "Find a filer ID by searching for all or part of a name."),
        "contributor_payee_search": ("person", "Trace contributions and payments by person or organization."),
        "address_search": ("pin", "Find transactions at a street address, in a city or by ZIP code."),
        "amended_transaction_chains": ("history", "Compare original transactions with their later versions."),
        "ask_database": ("ask", "Ask a question in plain English or check a read-only SQL query."),
    }),
    "analysis": ("Filers and committees", {
        "outside_money": ("outside", "Compare out-of-state funding, map contributors and follow money through Oregon committees."),
        "filer_summary": ("summary", "Review a filer’s transaction count, receipts and spending."),
        "filer_year_summary": ("calendar", "Compare each filer’s receipts and spending across years."),
        "filer_money_flow_summary": ("money", "See who paid a filer and who received money from them."),
        "entity_summary": ("people", "Group recurring contributors and payees by name and address."),
        "committee_transfers": ("transfer", "Trace payments between committees and other committee activity."),
        "committee_statement_history": ("document", "Look up committee officers, roles and registration changes over time."),
    }),
    "patterns": ("Investigations", {
        "committee_reconciliation": ("match", "Compare cash reports from each side of a committee transfer."),
        "investigation_patterns": ("network", "Follow return flows, two-step transfers and three-committee cycles."),
        "rapid_transfers": ("transfer", "Compare quick onward payments with the middle committee’s other cash activity."),
        "contribution_clusters": ("people", "Find equal gifts from people listing the same employer on the same day."),
        "spending_review": ("money", "Compare repeat payees with committee roles on the payment dates."),
        "committee_activity_patterns": ("activity", "Spot rapid transfers, repeated amounts and shifts in annual activity."),
        "coordination_patterns": ("timing", "Compare transfer timing, funding bursts and rapid pass-throughs."),
        "saved_findings": ("folder", "Revisit saved leads, review labels, notes and supporting records."),
    }),
    "review": ("Reporting and compliance", {
        "penalty_notices": ("notice", "Search final orders by filer, date, case status or penalty amount."),
        "reporting_review": ("review", "Review filing delays, clusters, amendments and penalty records."),
        "oregon_law_review": ("law", "Check disclosures against cited criteria for human review."),
    }),
}

FILTERS = {
    "all": "All modules",
    "search": "Search",
    "analysis": "Summaries",
    "patterns": "Investigations",
    "review": "Compliance",
    "other": "Other",
}

ICONS = {key: item[0] for _, entries in SECTIONS.values() for key, item in entries.items()}


def directory(registry):
    """Include new plugins even before they have a curated entry."""
    remaining = dict(registry)
    groups = []
    counts = {"all": len(registry)}
    for group, (title, entries) in SECTIONS.items():
        items = []
        for key, (icon, description) in entries.items():
            module = remaining.pop(key, None)
            if module:
                items.append((key, module.META, icon, description))
        if items:
            groups.append((group, title, items))
            counts[group] = len(items)
    if remaining:
        items = [(key, mod.META, "module", mod.META.get("description", ""))
                 for key, mod in sorted(remaining.items())]
        groups.append(("other", "Other modules", items))
        counts["other"] = len(items)
    return groups, counts
