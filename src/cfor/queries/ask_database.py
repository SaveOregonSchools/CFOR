"""Research with fixed, evidence-aware queries and an optional guarded SQL mode."""

from __future__ import annotations

from contextlib import closing
from queue import Empty, Queue
from secrets import token_urlsafe
from threading import Thread
import json
import os
import re
import sqlite3
import time
import urllib.request
from pathlib import Path
from typing import Iterable, List, Tuple

from flask import g, has_request_context

from cfor.access.web import is_admin
from cfor.queries import _ask_runs as runs
from cfor.queries._ask_plan import EXAMPLES, TOPICS, PROMPT
from cfor.queries._ask_research import research
from cfor.common import (
    connect_ro,
    html_escape,
    transaction_record_scope,
    transaction_source,
)


META = {
    "key": "ask_database",
    "name": "Ask the Campaign Finance Database",
    "description": "Ask about reported finances and inspect the sources and filters behind each answer.",
    "supports_record_scope": True,
}

HEADERS = ["question", "status", "generated_sql"]
META["headers"] = HEADERS

OLLAMA_ENDPOINTS = [
    value.strip()
    for value in os.getenv(
        "OLLAMA_ENDPOINTS", "http://localhost:11434/api/chat"
    ).split(",")
    if value.strip()
]
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "").strip()


def _timeout_setting() -> int:
    try:
        value = int(os.getenv("OLLAMA_TIMEOUT", "180"))
    except ValueError:
        value = 180
    return max(10, min(value, 600))


OLLAMA_TIMEOUT = _timeout_setting()

TRANSACTION_RELATIONS = {
    "transactions",
    "transactions_non_deleted",
    "transactions_all",
    "v_transactions_analysis",
    "v_transactions_active",
    "v_transactions_current_all",
}

TRANSACTION_COLUMNS = {
    # Source identity and provenance.
    "source_record_id", "source_filename", "source_file_order",
    "source_record_number", "source_line_number", "source_line_end_number",
    "source_format", "source_encoding", "tran_id", "original_id",
    "source_transaction_history_id",
    # Lifecycle, processing, and version scope.
    "tran_status", "source_status_code", "source_process_status",
    "source_process_status_code", "is_deleted", "is_complete",
    "version_count", "version_rank", "is_current_version", "is_superseded",
    "is_active_current", "is_default_visible", "chain_integrity_flags",
    # Source, cleaned, and audited dates.
    "tran_date", "tran_date_source_iso", "tran_date_iso",
    "attest_date_iso", "review_date_iso", "due_date_iso",
    "occptn_ltr_date_iso", "filed_date_iso", "exp_date_iso",
    "examination_letter_date_iso", "examination_due_date_iso",
    "amendment_review_date_iso", "source_update_date_iso",
    "tran_date_was_corrected", "tran_date_quality",
    "tran_date_correction_method", "tran_date_correction_confidence",
    "tran_date_correction_note",
    # Parties, classification, amounts, and filing people.
    "filer_id", "filer", "filer_norm", "contributor_payee",
    "contributor_payee_committee_id", "contributor_payee_norm",
    "contributor_payee_name_norm", "book_type", "subtype",
    "source_transaction_type", "source_transaction_type_code",
    "source_subtype_code", "transaction_direction",
    "is_committee_transaction", "is_misc_transaction", "amount_num",
    "aggregate_amount_num", "attest_by_name", "filed_by_name",
    "review_by_name",
    # Descriptive, location, and quality fields.
    "purpose_codes", "purp_desc", "purpose_desc_norm", "source_note",
    "source_payment_method", "source_payment_method_code", "occptn_txt",
    "occupation_norm", "emp_name", "emp_name_norm", "addr_line1",
    "addr_line2", "city", "state", "zip", "zip5", "county",
    "source_country", "is_oregon", "is_out_of_state", "address_full_norm",
    "quality_flags", "has_amount_issue", "text_repair_count",
    "text_undefined_byte_count",
}

APPROVED_COLUMNS = {
    **{relation: TRANSACTION_COLUMNS for relation in TRANSACTION_RELATIONS},
    "source_file_manifest": {
        "source_file_order", "source_filename", "source_format",
        "source_encoding", "delimiter", "quotechar", "source_bytes", "sha256",
        "header_count", "header_matches_expected", "data_rows_read", "valid_rows",
        "rejected_rows",
    },
    "transactions_raw": {
        "source_record_id", "source_filename", "source_file_order",
        "source_record_number", "source_line_number", "source_line_end_number",
        "source_format", "source_encoding", "tran_rsn", "tran_rsn_orig",
        "tran_hist_rsn", "cestat_cd", "stat_descr", "procstat_cd",
        "proc_status_descr", "tran_date", "tran_amt", "agate_amt", "filer_id",
        "filer_name", "cont_payee_name", "cont_cmitee_id", "trantype_cd",
        "trantype_descr", "subtype_cd", "subtype_descr", "note_txt", "update_date",
    },
    "transaction_date_corrections": {
        "source_record_id", "tran_id", "original_id", "source_filename",
        "source_line_number", "original_value", "original_iso", "effective_iso",
        "correction_applied", "method", "confidence", "evidence_tran_id", "note",
    },
    "transaction_date_field_issues": {
        "date_issue_id", "source_record_id", "tran_id", "field_name", "raw_value",
        "parsed_iso", "effective_iso", "correction_applied", "method",
        "confidence", "evidence", "issue_type", "note",
    },
    "filers": {
        "filer_id", "filer", "filer_norm", "transaction_count",
        "first_tran_date", "last_tran_date", "total_money_in", "total_money_out",
    },
    "entities": {
        "entity_name_norm", "entity_text_norm", "contributor_payee", "book_type",
        "emp_name", "emp_name_norm", "occupation", "occupation_norm",
        "address_full_norm", "city_norm", "state_norm", "zip5",
        "transaction_count", "first_tran_date", "last_tran_date", "total_amount",
    },
    "committee_money_edges": {
        "edge_id", "transaction_id", "original_id", "transaction_status",
        "transaction_date", "filed_date", "source_committee_id",
        "source_committee_name", "target_committee_id", "target_committee_name",
        "amount", "subtype", "reporter_committee_id", "reporter_committee_name",
        "reporter_role", "attested_by_name", "filed_by_name", "source_line_number",
    },
    "v_committee_money_edges": {
        "edge_id", "transaction_id", "original_id", "transaction_status",
        "transaction_date", "filed_date", "source_committee_id",
        "source_committee_name", "target_committee_id", "target_committee_name",
        "amount", "subtype", "reporter_committee_id", "reporter_committee_name",
        "reporter_role", "attested_by_name", "filed_by_name", "source_line_number",
        "corroborated_by_other_committee",
    },
    "committee_filing_people": {
        "filing_person_id", "committee_id", "committee_name", "person_name",
        "person_name_norm", "relationship_type", "relationship_detail",
        "source_type", "first_transaction_date", "last_transaction_date",
        "filing_record_count",
    },
    "committee_statements": {
        "statement_id", "committee_id", "committee_name", "committee_type",
        "status", "statement_type", "effective_at", "expiration_at",
        "election", "office_district_position", "candidate_party",
        "source_filename", "source_first_row_number",
    },
    "committee_statement_people": {
        "statement_person_id", "statement_id", "person_name",
        "person_name_norm", "role", "source_first_row_number",
        "source_occurrences",
    },
    "v_current_committee_statements": {
        "statement_id", "committee_id", "committee_name", "committee_type",
        "status", "statement_type", "effective_at", "expiration_at",
        "election", "office_district_position", "candidate_party",
        "source_filename", "source_first_row_number",
    },
    "v_committee_statement_history": {
        "statement_id", "committee_id", "committee_name", "committee_type",
        "status", "statement_type", "effective_at", "expiration_at",
        "election", "office_district_position", "candidate_party",
        "person_name", "person_name_norm", "role", "source_occurrences",
        "source_filename",
    },
    "campaign_finance_penalties": {
        "case_number", "filer_name", "filer_id", "violation", "penalty_amount",
        "status", "final_order_date", "violation_month", "violation_year",
        "source_filename", "imported_at",
    },
    "purpose_codes": {
        "source_record_id", "tran_id", "purpose_code", "purpose_code_norm"
    },
}
APPROVED_TABLES = set(APPROVED_COLUMNS)

FORBIDDEN_KEYWORDS = {
    "insert", "update", "delete", "drop", "alter", "create", "attach",
    "detach", "pragma", "vacuum", "replace", "truncate", "reindex", "begin",
    "commit", "rollback", "savepoint", "release", "analyze",
}
FORBIDDEN_FUNCTIONS = {
    "load_extension", "readfile", "writefile", "fts3_tokenizer", "randomblob",
    "zeroblob",
}
AGGREGATE_FUNCTIONS = {
    "avg", "count", "group_concat", "max", "min", "string_agg", "sum", "total",
}


def cancel(job):
    return runs.cancel(job)


def render_fields(form) -> str:
    f = form or {}
    mode = f.get("sql_mode", "research")
    model = (f.get("model") or OLLAMA_MODEL).strip()
    model_field = ""
    if not has_request_context() or is_admin():
        model_field = f"""
        <div class="row generate-fields model-options">
          <label>Ollama model<br><input name="model" value="{html_escape(model)}" style="width:220px;"></label>
        </div>"""
    generate_only = f.get("generate_only") in {True, "true", "on", "1"}
    question = f.get("question", "")
    token = f.get("_ask_run") or (f.get("context") if f.get("continue") else None)
    context = ""
    if token:
        try:
            previous = runs.lookup(token)
        except ValueError:
            pass
        else:
            if f.get("_ask_run"):
                question = ""
            context = f"""
            <div class="research-fields scope">
              <label><input type="checkbox" name="continue" value="1" checked> Continue this search</label>
              <input type="hidden" name="context" value="{html_escape(token)}">
              <div class="hint">{html_escape(previous.question)}<br>
                {html_escape(previous.summary)}<br>
                Try “What about 2024?” or “Which of those had penalties?”.
                Uncheck to start over. Examples start fresh.</div>
            </div>"""
    examples = "".join(
        f'<button type="submit" class="secondary" name="example" value="{html_escape(q)}">{html_escape(q)}</button>'
        for q in EXAMPLES
    )
    return f"""
    <input type="hidden" name="job" value="{token_urlsafe(18)}">
    <div class="row toolbar">
      <label><input type="radio" name="sql_mode" value="research" {'checked' if mode == 'research' else ''}> Research</label>
      <label><input type="radio" name="sql_mode" value="generate" {'checked' if mode == 'generate' else ''}> Generate SQL</label>
      <label><input type="radio" name="sql_mode" value="manual" {'checked' if mode == 'manual' else ''}> Manual SQL</label>
    </div>
    {context}
    <div class="row generate-fields">
      <label for="question">Campaign-finance question</label><br>
      <textarea id="question" name="question" rows="3" maxlength="1200" placeholder="Top 10 filers by cash contributions in 2025">{html_escape(question)}</textarea>
    </div>
    <div class="research-fields">
      <div class="toolbar">{examples}</div>
      <p class="hint">Use a filer ID or a quoted committee name. Research uses local queries.
        For unfamiliar phrasing, the configured model receives the question to suggest a topic.
        Answers contain up to 500 rows and expire after 30 minutes.</p>
    </div>
    <div class="row manual-fields">
      <label for="manual_sql">Existing SQLite SELECT/WITH query</label><br>
      <textarea id="manual_sql" name="manual_sql" rows="6" maxlength="32000" placeholder="End with LIMIT 500 or fewer.">{html_escape(f.get('manual_sql', ''))}</textarea>
    </div>
    {model_field}
    <div class="advanced-fields">
      <label><input type="checkbox" name="generate_only" {'checked' if generate_only else ''}> Validate SQL without running it</label>
      <p class="hint generate-fields">Ollama receives the question, schema and record scope. One repair may include SQL and error details.
        Verify the filters before relying on model-generated results.</p>
      <p class="hint manual-fields">Manual SQL uses the tables named in the query. No question is sent to Ollama.</p>
      <p class="hint">End a single approved read-only query with a numeric LIMIT of 1 to 500.</p>
    </div>
    """


def _schema_guide() -> str:
    return (
        Path(__file__).resolve().parents[1] / "ai" / "cfor_ai_schema.md"
    ).read_text(encoding="utf-8")


def _clean_sql(text: str) -> str:
    value = (text or "").strip()
    if value.startswith("```"):
        lines = value.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        value = "\n".join(lines).strip()
    if value.lower().startswith("sql\n"):
        value = value[4:].strip()
    return value


def _strip_comments(sql: str) -> str:
    value = re.sub(r"--.*?$", "", sql, flags=re.MULTILINE)
    return re.sub(r"/\*.*?\*/", "", value, flags=re.DOTALL).strip()


def _strip_strings(sql: str) -> str:
    return re.sub(r"'(?:''|[^'])*'", "''", sql)


def _mask_sql_literals(sql: str) -> str:
    """Mask quoted values and comments while preserving string positions."""
    chars = list(sql)
    index = 0
    quote = None
    while index < len(chars):
        char = chars[index]
        next_char = chars[index + 1] if index + 1 < len(chars) else ""
        if quote is None and char == "-" and next_char == "-":
            chars[index] = chars[index + 1] = " "
            index += 2
            while index < len(chars) and chars[index] not in "\r\n":
                chars[index] = " "
                index += 1
            continue
        if quote is None and char == "/" and next_char == "*":
            chars[index] = chars[index + 1] = " "
            index += 2
            while index < len(chars):
                if chars[index] == "*" and index + 1 < len(chars) and chars[index + 1] == "/":
                    chars[index] = chars[index + 1] = " "
                    index += 2
                    break
                chars[index] = " "
                index += 1
            continue
        if quote is None and char in {"'", '"', "`"}:
            quote = char
            chars[index] = " "
        elif quote is not None:
            chars[index] = " "
            if char == quote:
                if index + 1 < len(chars) and chars[index + 1] == quote:
                    chars[index + 1] = " "
                    index += 1
                else:
                    quote = None
        index += 1
    return "".join(chars)


def _group_by_spans(sql: str) -> list[tuple[int, int]]:
    """Locate GROUP BY expression spans, including those inside CTEs/subqueries."""
    masked = _mask_sql_literals(sql)
    group_pattern = re.compile(r"\bGROUP\s+BY\b", re.IGNORECASE)
    boundary_pattern = re.compile(
        r"\b(?:HAVING|WINDOW|ORDER\s+BY|LIMIT|UNION|INTERSECT|EXCEPT)\b",
        re.IGNORECASE,
    )
    spans = []
    for match in group_pattern.finditer(masked):
        base_depth = masked[: match.start()].count("(") - masked[: match.start()].count(")")
        depth = base_depth
        index = match.end()
        end = len(masked)
        while index < len(masked):
            char = masked[index]
            if char == "(":
                depth += 1
            elif char == ")":
                if depth == base_depth:
                    end = index
                    break
                depth -= 1
            elif depth == base_depth:
                boundary = boundary_pattern.match(masked, index)
                if boundary:
                    end = index
                    break
                if char == ";":
                    end = index
                    break
            index += 1
        spans.append((match.end(), end))
    return spans


def _split_sql_expressions(value: str) -> list[str]:
    masked = _mask_sql_literals(value)
    items = []
    start = 0
    depth = 0
    for index, char in enumerate(masked):
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif char == "," and depth == 0:
            items.append(value[start:index].strip())
            start = index + 1
    items.append(value[start:].strip())
    return [item for item in items if item]


def _select_projection_span(sql: str) -> tuple[int, int] | None:
    """Return the outer SELECT projection span, excluding SELECT and FROM."""
    masked = _mask_sql_literals(sql)
    select_pattern = re.compile(r"\bSELECT\b", re.IGNORECASE)
    from_pattern = re.compile(r"\bFROM\b", re.IGNORECASE)
    for match in select_pattern.finditer(masked):
        base_depth = masked[: match.start()].count("(") - masked[: match.start()].count(")")
        if base_depth != 0:
            continue
        depth = base_depth
        index = match.end()
        while index < len(masked):
            char = masked[index]
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
            elif depth == base_depth and from_pattern.match(masked, index):
                return match.end(), index
            index += 1
    return None


def _direct_selected_column(expression: str) -> tuple[str, str] | None:
    value = expression.strip()
    value = re.sub(r"^DISTINCT\s+", "", value, flags=re.IGNORECASE)
    match = re.match(
        r"^(?:([a-zA-Z_][a-zA-Z0-9_]*)\.)?"
        r"([a-zA-Z_][a-zA-Z0-9_]*)"
        r"(?:\s+(?:AS\s+)?[a-zA-Z_][a-zA-Z0-9_]*)?$",
        value,
        re.IGNORECASE,
    )
    if not match:
        return None
    return (match.group(1) or "").casefold(), match.group(2).casefold()


def _missing_filer_id_message(sql: str) -> str | None:
    span = _select_projection_span(sql)
    if not span:
        return None
    selected = [
        column
        for expression in _split_sql_expressions(sql[span[0]:span[1]])
        if (column := _direct_selected_column(expression)) is not None
    ]
    name_columns = [column for column in selected if column[1] in {"filer", "filer_name"}]
    has_filer_id = any(column[1] == "filer_id" for column in selected)
    if name_columns and not has_filer_id:
        names = ", ".join(
            f"{alias + '.' if alias else ''}{column}" for alias, column in name_columns
        )
        return (
            "Filer-level results must include filer_id whenever they directly "
            f"select a filer name ({names})."
        )
    return None


def _contains_aggregate(expression: str) -> bool:
    names = "|".join(sorted(AGGREGATE_FUNCTIONS))
    return bool(
        re.search(
            rf"\b(?:{names})\s*\(",
            _mask_sql_literals(expression),
            re.IGNORECASE,
        )
    )


def _aggregate_group_by_items(sql: str) -> list[str]:
    items = []
    for start, end in _group_by_spans(sql):
        items.extend(
            item for item in _split_sql_expressions(sql[start:end])
            if _contains_aggregate(item)
        )
    return items


def _repair_aggregate_group_by(sql: str) -> str | None:
    """Remove invalid aggregate grouping keys when valid keys remain."""
    replacements = []
    for start, end in _group_by_spans(sql):
        items = _split_sql_expressions(sql[start:end])
        kept = [item for item in items if not _contains_aggregate(item)]
        if len(kept) != len(items) and kept:
            replacements.append((start, end, " " + ", ".join(kept) + " "))
    if not replacements:
        return None
    repaired = sql
    for start, end, replacement in reversed(replacements):
        repaired = repaired[:start] + replacement + repaired[end:]
    return repaired


def _repair_filer_columns(sql: str, error: str) -> str | None:
    """Correct common committee-column hallucinations for one filers alias."""
    lowered_error = error.casefold()
    if not any(
        phrase in lowered_error
        for phrase in (
            "not a declared table or query alias",
            "is not approved for filers",
            "no such column",
        )
    ):
        return None
    filer_aliases = [alias for table, alias in _table_refs(sql) if table == "filers"]
    if len(set(filer_aliases)) != 1:
        return None
    filer_alias = filer_aliases[0]
    declared_aliases = {
        alias for _, alias in _table_refs(sql)
    } | _cte_names(sql)
    declared_aliases.update(
        alias.lower()
        for alias in re.findall(
            r"\)\s+AS\s+([a-zA-Z_][a-zA-Z0-9_]*)\b",
            _mask_sql_literals(sql),
            re.IGNORECASE,
        )
    )
    changed = False

    def replace(match):
        nonlocal changed
        qualifier = match.group(1)
        column = match.group(2).casefold()
        qualifier_key = qualifier.casefold()
        is_filer_alias = qualifier_key == filer_alias
        is_reported_unknown = (
            qualifier_key not in declared_aliases
            and f"{qualifier_key} is not a declared" in lowered_error
        )
        wrong_declared_column = (
            is_filer_alias
            and f"{qualifier_key}.{column} is not approved for filers" in lowered_error
        )
        missing_column = f"no such column: {qualifier_key}.{column}" in lowered_error
        if not (is_reported_unknown or wrong_declared_column or missing_column):
            return match.group(0)
        changed = True
        corrected = "filer_id" if column == "committee_id" else "filer"
        return f"{filer_alias}.{corrected}"

    repaired = re.sub(
        r"\b([a-zA-Z_][a-zA-Z0-9_]*)\.(committee_id|committee_name)\b",
        replace,
        sql,
        flags=re.IGNORECASE,
    )
    return repaired if changed else None


def _repair_missing_filer_id(sql: str, error: str) -> str | None:
    if "filer-level results must include filer_id" not in error.casefold():
        return None
    span = _select_projection_span(sql)
    if not span:
        return None
    refs = _table_refs(sql)
    alias_to_table = {alias: table for table, alias in refs}
    expressions = _split_sql_expressions(sql[span[0]:span[1]])
    source = None
    for expression in expressions:
        column = _direct_selected_column(expression)
        if not column or column[1] not in {"filer", "filer_name"}:
            continue
        alias, name_column = column
        table = alias_to_table.get(alias) if alias else None
        if (
            (table == "filers" or table in TRANSACTION_RELATIONS)
            and name_column == "filer"
        ):
            source = (alias or table, name_column)
            break
        if table == "campaign_finance_penalties" and name_column == "filer_name":
            source = (alias or table, name_column)
            break
    if source is None:
        return None

    qualifier, name_column = source
    id_expression = f"{qualifier}.filer_id"
    repaired = sql
    group_replacements = []
    for start, end in _group_by_spans(repaired):
        group_value = repaired[start:end]
        masked_group = _mask_sql_literals(group_value)
        has_name = bool(
            re.search(
                rf"\b{re.escape(qualifier)}\.{re.escape(name_column)}\b",
                masked_group,
                re.IGNORECASE,
            )
        )
        has_id = bool(
            re.search(
                rf"\b{re.escape(qualifier)}\.filer_id\b",
                masked_group,
                re.IGNORECASE,
            )
        )
        if has_name and not has_id:
            group_replacements.append((start, end, group_value.rstrip() + f", {id_expression} "))
    for start, end, replacement in reversed(group_replacements):
        repaired = repaired[:start] + replacement + repaired[end:]

    span = _select_projection_span(repaired)
    if not span:
        return None
    projection = repaired[span[0]:span[1]]
    distinct = re.match(r"\s*DISTINCT\b", projection, re.IGNORECASE)
    insert_at = span[0] + (distinct.end() if distinct else 0)
    return (
        repaired[:insert_at]
        + f" {id_expression} AS filer_id,"
        + repaired[insert_at:]
    )


def _known_error_repair(sql: str, error: str) -> str | None:
    filer_repair = _repair_filer_columns(sql, error)
    if filer_repair:
        return filer_repair
    identifier_repair = _repair_missing_filer_id(sql, error)
    if identifier_repair:
        return identifier_repair
    if "aggregate functions are not allowed in the group by clause" in error.casefold():
        return _repair_aggregate_group_by(sql)
    return None


def _cte_names(sql: str) -> set[str]:
    if not sql.lstrip().lower().startswith("with"):
        return set()
    return {
        match.lower()
        for match in re.findall(
            r"\b([a-zA-Z_][a-zA-Z0-9_]*)\s+AS\s*\(", sql, re.IGNORECASE
        )
    }


def _table_refs(sql: str) -> list[tuple[str, str]]:
    pattern = re.compile(
        r"\b(?:FROM|JOIN)\s+([a-zA-Z_][a-zA-Z0-9_]*)"
        r"(?:\s+(?:AS\s+)?([a-zA-Z_][a-zA-Z0-9_]*))?",
        re.IGNORECASE,
    )
    reserved = {
        "on", "where", "join", "left", "right", "inner", "outer", "cross",
        "group", "order", "limit", "union", "having", "window",
    }
    refs = []
    for table, alias in pattern.findall(_strip_strings(sql)):
        table_name = table.lower()
        alias_name = (alias or table).lower()
        if alias_name in reserved:
            alias_name = table_name
        refs.append((table_name, alias_name))
    return refs


def _validate_sql(sql: str) -> Tuple[bool, str]:
    if not sql or not sql.strip():
        return False, "No SQL was provided."
    cleaned = _strip_comments(sql)
    lowered = cleaned.lower().strip()
    without_trailing = lowered[:-1].strip() if lowered.endswith(";") else lowered
    if ";" in without_trailing:
        return False, "Multiple SQL statements are not allowed."
    if not (lowered.startswith("select") or lowered.startswith("with")):
        return False, "Only SELECT or WITH queries are allowed."

    code_only = _strip_strings(lowered)
    tokens = set(re.findall(r"\b[a-z_]+\b", code_only))
    forbidden = sorted(tokens & FORBIDDEN_KEYWORDS)
    if forbidden:
        return False, f"Forbidden SQL keyword found: {', '.join(forbidden)}"
    bad_functions = sorted(
        name for name in FORBIDDEN_FUNCTIONS
        if re.search(rf"\b{re.escape(name)}\s*\(", code_only)
    )
    if bad_functions:
        return False, f"Forbidden SQLite function found: {', '.join(bad_functions)}"

    bad_group_items = _aggregate_group_by_items(cleaned)
    if bad_group_items:
        return False, (
            "Aggregate functions are not allowed in the GROUP BY clause: "
            + ", ".join(bad_group_items)
        )

    limit_matches = re.findall(r"\bLIMIT\s+(\d+)\b", code_only, re.IGNORECASE)
    if not re.search(r"\blimit\s+[0-9]{1,3}(?:\s+offset\s+[0-9]{1,9})?\s*;?\s*$",
                     _mask_sql_literals(sql), re.IGNORECASE):
        return False, "End the outer query with a numeric LIMIT of 1 to 500."
    if any(len(value) > 3 or not 1 <= int(value) <= 500 for value in limit_matches):
        return False, "Every numeric LIMIT must be between 1 and 500."

    ctes = _cte_names(cleaned)
    refs = _table_refs(cleaned)
    unknown = sorted({table for table, _ in refs if table not in APPROVED_TABLES and table not in ctes})
    if unknown:
        return False, "SQL references non-approved table/view(s): " + ", ".join(unknown)
    if not any(table in APPROVED_TABLES for table, _ in refs):
        return False, "No approved table or view reference was found."

    alias_to_table: dict[str, str | None] = {}
    for table, alias in refs:
        if table in APPROVED_TABLES:
            alias_to_table[alias] = table
            alias_to_table[table] = table
        elif table in ctes:
            alias_to_table[alias] = None
            alias_to_table[table] = None
    derived_aliases = {
        alias.lower()
        for alias in re.findall(
            r"\)\s+AS\s+([a-zA-Z_][a-zA-Z0-9_]*)\b",
            _mask_sql_literals(cleaned),
            re.IGNORECASE,
        )
    }
    for alias in derived_aliases:
        alias_to_table.setdefault(alias, None)
    problems = []
    for alias, column in re.findall(
        r"\b([a-zA-Z_][a-zA-Z0-9_]*)\.([a-zA-Z_][a-zA-Z0-9_]*)\b",
        _strip_strings(cleaned),
    ):
        table = alias_to_table.get(alias.lower(), "unknown_alias")
        if table == "unknown_alias":
            problems.append(f"{alias} is not a declared table or query alias")
            continue
        if table is None:
            continue
        if column.lower() not in APPROVED_COLUMNS[table]:
            problems.append(f"{alias}.{column} is not approved for {table}")
    if problems:
        return False, "Unknown or non-approved column reference(s): " + "; ".join(sorted(set(problems)))
    identifier_message = _missing_filer_id_message(cleaned)
    if identifier_message:
        return False, identifier_message
    return True, "SQL passed validation."


def _validate_with_known_repairs(
    sql: str, *, allow_repair: bool
) -> tuple[bool, str, str, bool]:
    """Validate and repeatedly apply only deterministic, schema-safe repairs."""
    repaired = False
    for _ in range(4):
        valid, message = _validate_sql(sql)
        if valid or not allow_repair:
            return valid, message, sql, repaired
        replacement = _known_error_repair(sql, message)
        if not replacement or replacement == sql:
            return valid, message, sql, repaired
        sql = replacement
        repaired = True
    valid, message = _validate_sql(sql)
    return valid, message, sql, repaired


def _extract_content(data: dict) -> str:
    message = data.get("message") if isinstance(data, dict) else None
    if isinstance(message, dict) and message.get("content"):
        return str(message["content"]).strip()
    for key in ("response", "content", "text"):
        if isinstance(data, dict) and data.get(key):
            return str(data[key]).strip()
    return ""


def _call_messages(messages: list[dict], model: str, *, topics=()) -> Tuple[str, str]:
    # Evidence briefs share this transport but retain a separate prose budget.
    narrative = not topics and not runs.in_search()
    options = {"temperature": 0.1 if narrative else 0, "num_ctx": 8192,
               "num_predict": 80 if topics else 1200}
    if narrative:
        options["top_p"] = 0.9
    body = {"model": model, "messages": messages, "stream": False,
            "think": False, "keep_alive": "30m", "options": options}
    if topics:
        body["format"] = {
            "type": "object", "properties": {"topic": {"type": "string", "enum": list(topics)}},
            "required": ["topic"], "additionalProperties": False,
        }
    payload = json.dumps(body).encode("utf-8")
    if narrative and has_request_context():
        # Evidence briefs use the same revocation checks without adopting
        # the shorter Ask timeout or changing the model's prose settings.
        with runs.running(None, timeout=OLLAMA_TIMEOUT * max(1, len(OLLAMA_ENDPOINTS))):
            return _send_payload(payload, narrative, topics)
    return _send_payload(payload, narrative, topics)


def _send_payload(payload, narrative, topics):
    errors = []
    for endpoint in OLLAMA_ENDPOINTS:
        runs.check(recheck=True)
        timeout = runs.remaining(OLLAMA_TIMEOUT if narrative else min(45, OLLAMA_TIMEOUT))
        result = Queue(maxsize=1)

        def send(url=endpoint, out=result, seconds=timeout):
            try:
                request = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(request, timeout=seconds) as response:
                    data = json.loads(response.read().decode("utf-8", errors="replace"))
                out.put((_extract_content(data), "empty model response"))
            except Exception as exc:
                # A malformed or truncated response must also wake the waiter.
                out.put(("", str(exc)))

        # A cancelled network request may finish remotely. Only this caller
        # can read SQL or publish an answer, and it checks the shared budget.
        worker = Thread(target=send, daemon=True)
        worker.start()
        while True:
            runs.check()
            try:
                content, reason = result.get(timeout=0.1)
                break
            except Empty:
                if not worker.is_alive() and result.empty():
                    content, reason = "", "incomplete response"
                    break
        if content:
            runs.check(recheck=True)
            return "ok", content if topics or narrative else _clean_sql(content)
        errors.append(f"{endpoint}: {reason}")
    message = "Could not get a usable response from Ollama."
    if not has_request_context() or is_admin():
        message += "\n" + "\n".join(errors)
    return "error", message


def _infer_topic(question, model):
    status, raw = _call_messages([{"role": "system", "content": PROMPT},
                                  {"role": "user", "content": question}], model, topics=tuple(TOPICS))
    if status != "ok":
        raise ValueError("The model could not suggest a topic. Try a Research example or Manual SQL.")
    try:
        value = json.loads(raw)
    except ValueError:
        return "clarify"
    if (not isinstance(value, dict) or set(value) != {"topic"}
            or not isinstance(value["topic"], str) or value["topic"] not in TOPICS):
        return "clarify"
    return value["topic"]


def _transaction_scope_instruction(record_scope: str) -> str:
    relation = transaction_source({"record_scope": record_scope})
    return (
        f"The user selected '{relation}' as the transaction record relation. "
        f"Whenever the query reads transaction records, use exactly '{relation}' "
        "and do not substitute another transaction table or view with a broader "
        "or narrower record scope."
    )


def _money_instruction(question):
    if re.search(r"\bgross receipts?\b", question, re.I):
        return "Gross receipts use transaction_direction = 'money_in' with no contribution subtype restriction."
    if re.search(r"\bwaived\b", question, re.I) and re.search(r"\bpenalt", question, re.I):
        return ("For waived cases use status = 'Case Closed - Penalty Waived/Mitigation'. "
                "Filter dates on final_order_date, and include case_number.")
    if re.search(r"\bcash expenditures?\b", question, re.I):
        return ("Filter WHERE subtype = 'Cash Expenditure'. Apply per-payment thresholds to "
                "amount_num before grouping. Use ISO date strings without integer casts. "
                "For totals by payee, group by contributor_payee and order by SUM(amount_num) DESC.")
    if not re.search(r"\b(?:contributions?|donors?|donations?)\b", question, re.I):
        return ""
    cash = bool(re.search(r"\bcash\b", question, re.I))
    inkind = bool(re.search(r"\bin[- ]kind\b", question, re.I))
    if cash != inkind:
        subtype = "Cash Contribution" if cash else "In-Kind Contribution"
        return f"For this question filter WHERE subtype = '{subtype}' only. Do not combine other subtypes."
    return ("Use WHERE subtype IN ('Cash Contribution', 'In-Kind Contribution') for all contributions. "
            "Rank donors by SUM(amount_num) DESC grouped by contributor_payee.")


def _generate(
    question: str, model: str, record_scope: str = "default"
) -> Tuple[str, str]:
    system = f"""
You are an expert SQLite SQL generator for an Oregon campaign-finance research database.
Convert the user's question into exactly one SQLite SELECT or WITH query.
Return SQL only: no explanation, markdown, or backticks.
Use only the schema guide. Always include a numeric LIMIT of 500 or fewer.
{_transaction_scope_instruction(record_scope)}
Use committee_money_edges with reporter_role='target' for recipient-reported
cash contributions or reporter_role='source' for sender-reported cash expenditures.
Never total both reporting sides. Compare transfers in Research.
Group by filer ID before attaching names. Do not join filers directly to transactions.
Use inclusive ISO date bounds and preserve missing amounts as NULL.
Use the exact filer IDs and years. For top N, order by the measure DESC and end with LIMIT N.
{_money_instruction(question)}
Whenever a result row directly identifies a filer or committee, select filer_id
as the first result column alongside the name and include it in GROUP BY when needed.
Use only table aliases that are declared in FROM or JOIN. The filers table uses
filer_id and filer, not committee_id or committee_name.
GROUP BY must contain only non-aggregate grouping expressions. Never put SUM,
COUNT, AVG, MIN, MAX, or another aggregate function in GROUP BY.
Do not imply that an unusual pattern or penalty record proves wrongdoing.

SCHEMA GUIDE:
{_schema_guide()}
    """.strip()
    return _call_messages(
        [
            {"role": "system", "content": system},
            {"role": "user", "content": f"Question:\n{question}\n\nReturn SQL only."},
        ],
        model,
    )


def _repair(
    question: str,
    sql: str,
    error: str,
    model: str,
    record_scope: str = "default",
) -> Tuple[str, str]:
    system = f"""
Repair one SQLite query for the CFOR database. Return SQL only, with no markdown
or explanation. It must be a single SELECT/WITH statement using only the schema
guide and must include LIMIT 500 or fewer.
{_transaction_scope_instruction(record_scope)}
{_money_instruction(question)}
Use the requested IDs, dates and ranking size. For top N order by the measure DESC and end with LIMIT N.
Use only table aliases declared in FROM or JOIN and re-check every selected
column against the schema guide.
Whenever rows identify filers or committees by name, include filer_id as the
first selected column and grouping key. Do not add filer_id to a global aggregate.
GROUP BY must contain only non-aggregate grouping expressions. Never put an
aggregate function such as SUM or COUNT in GROUP BY.

SCHEMA GUIDE:
{_schema_guide()}
    """.strip()
    user = f"""Original question:
{question}

SQL to repair:
{sql}

Validator or SQLite error:
{error}

Return only the complete repaired SQL.
    """.strip()
    return _call_messages(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        model,
    )


def _authorize(conn, sql, generated_scope):
    """Allow direct reads by column and internal reads by trusted view dependency."""
    allowed = APPROVED_TABLES.copy()
    selected = transaction_source({"record_scope": generated_scope})
    if generated_scope is not None:
        allowed.difference_update(TRANSACTION_RELATIONS - {selected})
        if generated_scope != "all":
            allowed.discard("transactions_raw")
        if generated_scope != "default":
            allowed.difference_update({"committee_money_edges", "v_committee_money_edges", "filers", "entities"})
        allowed.discard("v_committee_money_edges")

    tables = {table for table, _ in _table_refs(_strip_comments(sql))}
    if generated_scope is not None:
        forbidden = (tables & APPROVED_TABLES) - allowed
        if forbidden:
            raise ValueError(f"Use only {selected} for transaction records. Unsupported source: {', '.join(sorted(forbidden))}.")
        if ("filers" in tables and len(tables & APPROVED_TABLES) > 1 and
                re.search(r"\bjoin\s+filers\b|\bfrom\s+filers\b.*\bjoin\b", _mask_sql_literals(sql), re.I | re.S)
                and conn.execute("SELECT 1 FROM filers GROUP BY filer_id HAVING COUNT(*) > 1 LIMIT 1").fetchone()):
            raise ValueError("A filer ID may have multiple names. Group transactions by filer_id without joining filers.")

    dependencies = set()

    def observe(action, table, column, schema, source):
        if action == sqlite3.SQLITE_READ and source:
            dependencies.add((table, column, schema, source))
        return sqlite3.SQLITE_OK

    views = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='view'")}
    conn.set_authorizer(observe)
    for table in views & allowed & tables:
        conn.execute(f'SELECT * FROM "{table}" LIMIT 0')

    def authorize(action, table, column, schema, source):
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION and (column or "").lower() not in FORBIDDEN_FUNCTIONS | {"shell", "edit"}:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ:
            if (table, column, schema, source) in dependencies:
                return sqlite3.SQLITE_OK
            name = (table or "").lower()
            if name in allowed and (not column or column.lower() in APPROVED_COLUMNS[name]):
                return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    conn.set_authorizer(authorize)


def _run_sql(sql, generated_scope=None, *, explain=False):
    with closing(connect_ro()) as conn:
        started = time.monotonic()
        conn.set_progress_handler(lambda: runs.stopped() or time.monotonic() - started > 30, 10000)
        conn.execute("PRAGMA query_only = ON")
        if hasattr(conn, "setlimit"):
            conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1024 * 1024)
        _authorize(conn, sql, generated_scope)
        cursor = conn.execute(("EXPLAIN QUERY PLAN " if explain else "") + sql)
        return runs.read(cursor)


def _result_rows(sql: str, status: str, headers: List[str], rows: List[Tuple]):
    output_headers = ["generated_sql", "sql_status", *headers]
    if not rows:
        return output_headers, [(sql, status)]  # Metadata only, no synthetic data row.
    return output_headers, [
        (sql if index == 0 else "", status if index == 0 else "", *row)
        for index, row in enumerate(rows)
    ]


def _check_generated(question, sql):
    """Reject plausible but wrong reporting-side and contribution totals."""
    clean = _strip_comments(sql).lower()
    tables = {name for name, _ in _table_refs(clean)}
    if re.search(r"\bcast\s*\(\s*(?:\w+\.)?\w*date_iso\s+as\s+(?:int\w*|real|numeric)\b", clean):
        raise ValueError("Compare ISO date strings directly against YYYY-MM-DD bounds.")
    if "campaign_finance_penalties" in tables and re.search(r"\bwaived\b", question, re.I):
        if not re.search(r"\bstatus\s*=\s*'case closed - penalty waived/mitigation'", clean):
            raise ValueError(_money_instruction(question))
    if re.search(r"\bcash expenditures?\b", question, re.I) and not re.search(
            r"\bsubtype\s*=\s*'cash expenditure'", clean):
        raise ValueError(_money_instruction(question))
    if re.search(r"\btop\s+\d+\s+donors?\b", question, re.I) and not re.search(
            r"\bsum\s*\(", clean):
        raise ValueError("Rank donors by summed contributions grouped by contributor_payee.")
    ids = re.findall(r"\b(?:filer|committee|pac)(?:\s+id)?\s*[:#]?\s*(\d+)\b", question, re.I)
    for subject in ids:
        if not re.search(rf"\b(?:filer_id|\w*committee_id)\s*(?:==?|in\s*\([^)]*?)\s*['\"]?(?<!\d){subject}\b", clean):
            raise ValueError(f"Filter explicitly by the requested committee ID {subject}.")
    for year in re.findall(r"\b(?:in|during|for|year)\s+((?:19|20)\d{2})\b", question, re.I):
        if not re.search(rf"\b{year}\b", clean):
            raise ValueError(f"Filter explicitly by the requested year {year}.")
    top = re.search(r"\btop\s+(\d+)\b", question, re.I)
    if top and (not re.search(r"\border\s+by\b", clean)
                or not re.search(rf"\blimit\s+{top[1]}\s*;?\s*$", clean)):
        raise ValueError(f"Rank the requested measure using ORDER BY and LIMIT {top[1]}.")
    if "committee_money_edges" in tables:
        role = re.search(r"\b(?:where|and)\s+\(*\s*(?:\w+\.)?reporter_role\s*=\s*'(source|target)'", clean)
        if not role or re.search(r"\bor\b", _strip_strings(clean)):
            raise ValueError("Choose one reporter_role in WHERE. Compare both sides using Research.")
        if (re.search(r"\breceiv\w*\b", question, re.I) and role[1] != "target" or
                re.search(r"\b(?:sent|paid)\b", question, re.I) and role[1] != "source"):
            raise ValueError("Use the correct reporting side for the question.")
    if re.search(r"\bgross receipts?\b", question, re.I):
        if (not tables & TRANSACTION_RELATIONS or not re.search(
                r"\b(?:where|and|when)\s+\(*\s*(?:\w+\.)?transaction_direction\s*=\s*'money_in'", clean)
                or re.search(r"\b(?:where|and|or)\s+\(*\s*(?:\w+\.)?subtype\b", clean)):
            raise ValueError(_money_instruction(question))
    elif re.search(r"\b(?:contributions?|donors?|donations?)\b", question, re.I):
        cash = bool(re.search(r"\bcash\b", question, re.I))
        inkind = bool(re.search(r"\bin[- ]kind\b", question, re.I))
        expected = {"cash contribution", "in-kind contribution"}
        if cash != inkind:
            expected = {"cash contribution" if cash else "in-kind contribution"}
        condition = re.search(
            r"\b(?:where|and|when)\s+\(*\s*(?:\w+\.)?subtype\s*(?:==?\s*('[^']*')|in\s*\(([^()]*)\))", clean)
        values = {item.strip() for item in (condition[1] or condition[2]).split(",")} if condition else set()
        if (values != {f"'{key}'" for key in expected} or re.search(r"\bor\b", _strip_strings(clean))
                or len(re.findall(r"\bsubtype\s*(?:==?|in\s*\()", _strip_strings(clean))) > 1):
            raise ValueError(_money_instruction(question))
    if re.search(r"\b(?:coalesce|ifnull)\s*\(\s*(?:\w+\.)?(?:amount_num|penalty_amount)\s*,\s*0\b", clean):
        raise ValueError("Keep unknown reported amounts as NULL.")


def _validated_run(question, sql, model, allow_repair, record_scope="default", *, explain=False):
    repaired = retried = False
    for _ in range(5):
        runs.check()
        valid, message, sql, changed = _validate_with_known_repairs(sql, allow_repair=allow_repair)
        repaired |= changed
        error = "validation_error"
        if valid:
            try:
                if allow_repair:
                    _check_generated(question, sql)
                headers, rows = _run_sql(sql, record_scope if allow_repair else None, explain=explain)
                runs.check()
                if explain:
                    return HEADERS, [(question, "validated_draft", sql)]
                status = "validated_repaired" if repaired else "validated"
                return _result_rows(sql, status, headers, rows)
            except (sqlite3.Error, ValueError) as exc:
                runs.check()
                message = str(exc)
                if isinstance(exc, sqlite3.Error):
                    error = "sql_error_after_repair" if retried else "sql_error"
                if "interrupted" in message or "too large" in message:
                    break
                if allow_repair:
                    replacement = _known_error_repair(sql, message)
                    if replacement and replacement != sql:
                        sql, repaired = replacement, True
                        continue
        if not allow_repair or retried:
            break
        repair_status, replacement = _repair(question, sql, message, model, record_scope)
        if repair_status != "ok":
            break
        sql, retried, repaired = replacement, True, True
    return HEADERS, [(question, error, f"{message}\n\nSQL:\n{sql}")]


def _cache_key(form) -> tuple:
    f = form or {}
    return (
        f.get("sql_mode", "research"),
        (f.get("example") or f.get("question") or "").strip(),
        (f.get("manual_sql") or "").strip(),
        (f.get("model") or OLLAMA_MODEL).strip(),
        f.get("generate_only") in {True, "true", "on", "1"},
        transaction_record_scope(f),
        f.get("context") if f.get("continue") == "1" and not f.get("example") else None,
    )


def run(form):
    # A browser must never be able to supply a previously formatted answer.
    f = form if form is not None else {}
    for name in ("_ask_summary", "_ask_run"):
        f.pop(name, None)
    key = _cache_key(f)
    cache_key = runs.owner(), key
    cached = g.get("ask_result") if has_request_context() else None
    if cached and cached[0] == cache_key:
        return cached[1], cached[2]
    mode, question, manual_sql, model, draft, record_scope, context = key
    if mode not in {"research", "generate", "manual"}:
        raise ValueError("Choose Research, Generate SQL or Manual SQL.")
    if len(question) > 1200 or len(manual_sql) > 32000:
        raise ValueError("Shorten the question or SQL statement.")
    if mode != "manual" and not question:
        raise ValueError("Enter a question or choose a Research example.")
    with runs.running(f.get("job")):
        if mode == "research":
            stamp = runs.release()
            previous = runs.lookup(context) if context else None
            infer = (lambda text: _infer_topic(text, model)) if model else None
            answer = research(question, record_scope, previous, infer)
            headers, rows = answer.headers, answer.rows
            if has_request_context():
                f["_ask_run"] = runs.remember(answer, stamp)
                f["_ask_summary"] = answer.summary
        elif mode == "manual":
            headers, rows = _validated_run("Manual SQL", manual_sql, model, False, explain=draft)
        elif not model:
            raise ValueError("Set OLLAMA_MODEL or enter a model name.")
        else:
            if re.search(r"\b(?:forecast|predict|prove|illegal|fraud|wrongdoing)\b", question, re.I):
                raise ValueError("Ask about reported records, without forecasting or drawing legal conclusions.")
            status, sql = _generate(question, model, record_scope)
            if status != "ok":
                raise ValueError(sql)
            headers, rows = _validated_run(question, sql, model, True, record_scope, explain=draft)
    if has_request_context():
        g.ask_result = cache_key, headers, rows
    return headers, rows


def _export(form):
    if form.get("run_id"):
        answer = runs.lookup(form["run_id"])
        return answer.headers, answer.rows
    headers, rows = run(form)
    if headers[:2] == ["generated_sql", "sql_status"]:
        return headers[2:], [tuple(row[2:]) for row in rows if len(row) > 2]
    return headers, rows


def export_headers(form):
    return _export(form)[0]


def export_rows(form) -> Iterable[Tuple]:
    return _export(form)[1]
