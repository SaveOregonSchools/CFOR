"""Shared presentation, context and candidate selection for cash patterns."""

from __future__ import annotations

from collections import Counter, defaultdict
import sqlite3

from cfor.common import html_escape
from cfor.review_store import all_excluded_ids, review_action_html, stable_finding_id


ASSESSMENT_HEADERS = [
    "review_queue", "evidence_quality", "ranking_reason", "other_candidates", "next_check",
]
LEADS = "Money-flow leads"
EXPLANATIONS = "Possible reporting explanations"
UNCERTAIN = "Insufficient information"


def controls(form):
    queues = "".join(
        f'<option value="{key}"{" selected" if form.get("queue") == key else ""}>{label}</option>'
        for key, label in (("all", "All review queues"), ("leads", LEADS),
                           ("explanations", EXPLANATIONS), ("uncertain", UNCERTAIN))
    )
    checked = " checked" if form.get("show_overlaps") == "1" else ""
    return f"""
    <div class="row">
      <label>Review queue<br><select name="queue">{queues}</select></label>
      <label><input type="checkbox" name="show_overlaps" value="1"{checked}>
        Show overlapping candidates individually</label>
    </div>
    <p class="hint">Cash reports only. Possible date or split matches count once in
    these estimates. Check all attached report IDs before relying on an amount.
    Dates use each group's earliest report. Other reports may fall outside the period.
    Interest ranks review priority. Evidence quality describes reporting support.</p>"""


def options(form):
    return {
        "queue": {"leads": LEADS, "explanations": EXPLANATIONS,
                  "uncertain": UNCERTAIN}.get(form.get("queue")),
        "show_overlaps": form.get("show_overlaps") == "1",
    }


def split_ids(text):
    return [value.strip() for value in (text or "").split(",") if value.strip()]


def committee_name(conn, committee_id):
    """Older standalone ledgers lack the optional filer directory."""
    try:
        row = conn.execute(
            "SELECT filer FROM filers WHERE filer_id = ?", (committee_id,)
        ).fetchone()
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc):
            raise
        row = conn.execute("""
            SELECT source_committee_name FROM committee_money_edges WHERE source_committee_id = ?
            UNION ALL
            SELECT target_committee_name FROM committee_money_edges WHERE target_committee_id = ?
            LIMIT 1
        """, (committee_id, committee_id)).fetchone()
    return row[0] if row and row[0] else "Unknown committee"


def common_names(conn):
    """A recurring filing-service name is context only, even when a role overlaps."""
    if conn is None:
        return set()
    return {r[0] for r in conn.execute("""
        SELECT person_name_norm FROM committee_filing_people
        WHERE relationship_type IN ('attester', 'statement_role')
        GROUP BY person_name_norm HAVING COUNT(DISTINCT committee_id) >= 20
    """)}


def uncommon_overlap(names, common):
    return any(n.strip() and n.strip().lower() not in common for n in names.split(";"))


def filing_index(conn, rows):
    """Fetch each committee once and coalesce overlapping spans for the same name."""
    if conn is None or not rows:
        return None
    ids = sorted({k for row in rows for k in split_ids(row["committee_ids"])})
    first = min(r["first_date"] for r in rows)
    last = max(r["last_date"] for r in rows)
    names = defaultdict(dict)
    has_detail = any(r[1] == "relationship_detail" for r in
                     conn.execute("PRAGMA table_info(committee_filing_people)"))
    detail = "COALESCE(relationship_detail, 'role')" if has_detail else "'role'"
    for start in range(0, len(ids), 900):
        batch = ids[start:start + 900]
        found = conn.execute(f"""
            SELECT committee_id, person_name_norm, person_name,
                   first_transaction_date, last_transaction_date,
                   CASE WHEN relationship_type = 'attester' THEN 'attester'
                        ELSE 'statement ' || {detail} END AS role
            FROM committee_filing_people
            WHERE committee_id IN ({','.join('?' for _ in batch)})
              AND relationship_type IN ('attester', 'statement_role')
              AND first_transaction_date <= ? AND last_transaction_date >= ?
            ORDER BY committee_id, person_name_norm, role, first_transaction_date
        """, [*batch, last, first])
        for committee, key, name, left, right, role in found:
            spans = names[committee].setdefault(key, [])
            if spans and spans[-1][3] == role and left <= spans[-1][1]:
                start_day, stop_day, old, _ = spans[-1]
                spans[-1] = (start_day, max(stop_day, right), max(old, name), role)
            else:
                spans.append((left, right, name, role))
    return names


def shared_names(index, ids, first_date, last_date, *, examples=None):
    """Require the recorded date ranges on two committees to overlap each other."""
    if not isinstance(index, dict):
        index = filing_index(index, [dict(committee_ids=", ".join(ids),
                                          first_date=first_date, last_date=last_date)])
    active = defaultdict(list)
    matched = defaultdict(set)
    labels = {}
    for committee in ids:
        for key, spans in index.get(committee, {}).items():
            for left, right, name, role in spans:
                if left > last_date or right < first_date:
                    continue
                for previous, start, stop, other, prior_role in active[key]:
                    if previous != committee and start <= right and stop >= left:
                        matched[key].update((committee, previous))
                        labels[key] = max(labels.get(key, ""), name, other)
                        if examples is not None:
                            examples.setdefault(key, (
                                f"{name} appears as {prior_role} for {previous} and {role} "
                                f"for {committee} during overlapping record spans."
                            ))
                active[key].append((committee, left, right, name, role))
    keys = sorted(matched, key=lambda k: (-len(matched[k]), labels[k]))
    return "; ".join(labels[k] for k in keys[:10])


def role_context(index, row):
    if not index:
        return ""
    examples = {}
    for span in row.get("instances", [row]):
        shared_names(index, split_ids(row["committee_ids"]), span["first_date"],
                     span["last_date"], examples=examples)
        if examples:
            return " " + next(iter(examples.values())) + " Verify identity and role dates."
    return ""


def assess(row):
    """Keep evidentiary support separate from the detector's interest score."""
    counts = Counter(split_ids(row.get("statuses")))
    row["counts"] = counts
    n = sum(counts.values()) or 1
    uncertain = counts["ambiguous"] + counts["cannot_evaluate"]
    other = int(row.get("other_purposes") or 0)
    if uncertain or other or counts["unmatched"] == n:
        queue = UNCERTAIN
    elif counts["possible"] or counts["combined"]:
        queue = EXPLANATIONS
    else:
        queue = LEADS
    labels = {"matched": "same-date pairs", "possible": "date differences",
              "combined": "possible split groups", "unmatched": "one-sided",
              "ambiguous": "ambiguous", "cannot_evaluate": "unverified IDs"}
    parts = [f"{counts[k]} {label}" for k, label in labels.items() if counts[k]]
    if other:
        parts.append(f"{other} other purposes")
    if row.get("unknown_purposes"):
        parts.append(f"{row['unknown_purposes']} unknown purposes")
    row["queue"] = queue
    row["quality"] = ", ".join(parts) or "Unverified"
    # A possible grouping is weaker support than an exact reciprocal report.
    row["support_points"] = round(
        (12 * counts["matched"] + 5 * counts["possible"] + 2 * counts["combined"]
         - 22 * uncertain - 18 * other - 8 * counts["unmatched"]) / n
    )


def payload(row):
    return {key: row[key] for key in (
        "pattern_type", "first_date", "last_date", "committee_ids", "transaction_ids",
    )}


def eligible(module, rows, opts, *, excluded=None):
    """Discard exact exclusions before grouping so a hidden lead cannot hide others."""
    candidates = [r for r in rows if not opts.get("queue") or opts["queue"] == r["queue"]]
    if excluded is None:
        excluded = all_excluded_ids(module)
    if not excluded:
        return candidates
    active = []
    for row in candidates:
        data = payload(row)
        if stable_finding_id(module, data) in excluded:
            continue
        legacy = row.get("legacy_ids")
        if legacy and legacy != row["transaction_ids"]:
            if stable_finding_id(module, dict(data, transaction_ids=legacy)) in excluded:
                continue
        if any(stable_finding_id(module, dict(data, **old)) in excluded
               for old in row.get("prior_paths", ())):
            continue
        active.append(row)
    return active


def group_ranked(rows, opts, *, paths=False):
    """Keep the best representative, with the competing evidence available on request.

    Never join groups transitively. An alternative must overlap the representative
    itself, or one long chain of overlapping windows could swallow a whole year.
    """
    selected = []
    owners = defaultdict(list)
    for row in rows:
        evidence = row["flow_ids"]
        if row["pattern_type"].startswith("Annual") or opts.get("show_overlaps"):
            evidence = set()
        matches = sorted({idx for value in evidence for idx in owners.get(value, ())})
        for idx in matches:
            leader = selected[idx]
            other = leader["flow_ids"]
            pass_through = (row["pattern_type"].startswith("Rapid pass-through")
                            and leader["pattern_type"] == row["pattern_type"]
                            and row["committee_b_id"] == leader["committee_b_id"])
            if (paths or pass_through or evidence <= other or other <= evidence
                    or len(evidence & other) >= 0.8 * len(evidence | other)):
                leader["alternatives"].append(row)
                break
        else:
            if len(selected) < opts["max_rows"]:
                for value in evidence:
                    owners[value].append(len(selected))
                row["alternatives"] = []
                selected.append(row)
    return selected


def assessment_columns(module, row, explanation, reason, follow_up):
    """The saved finding references the shown evidence, never a competing theory."""
    alternatives = row["alternatives"]
    count = len(alternatives)
    if row["queue"] == UNCERTAIN:
        follow_up = "Check filer IDs, missing reports and payment purposes. " + follow_up
    elif row["queue"] == EXPLANATIONS:
        follow_up = "Check the grouped dates and amounts against the original reports. " + follow_up
    data = dict(payload(row), explanation=explanation, interest_score=row["score"],
                review_queue=row["queue"], evidence_quality=row["quality"],
                ranking_reason=reason, other_candidates=count, next_check=follow_up)
    finding_id, action = review_action_html(module, data)
    if alternatives:
        lines = "".join(
            "<li>" + html_escape(
                f"{r['pattern_type']} · {r['first_date']} to {r['last_date']} · "
                f"score {r['score']} · reports {r['transaction_ids']}"
            ) + "</li>" for r in alternatives[:10]
        )
        action = (
            f"<details><summary>{count} overlapping candidate(s)</summary>"
            f"<ol>{lines}</ol>Showing up to 10. Select individual candidates to review "
            "or export them separately. Saving here attaches only the main finding.</details>"
            + action
        )
    return (row["queue"], row["quality"], reason, count, follow_up, finding_id, action)
