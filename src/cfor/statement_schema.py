"""Import Oregon Statement of Organization history into CFOR."""

from __future__ import annotations

import csv
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path


DATASET_NAME = "oregon_statements_of_organization"
EXPECTED_HEADERS = [
    "COMMITTEE_ID",
    "COMMITEE_NAME",
    "COMMITTEE_TYPE",
    "STATUS",
    "STATEMENT_TYPE",
    "EFFCTIVE_DATE",
    "EXPIRATION_DATE",
    "NAME",
    "ROLE",
    "ELECTION",
    "OFF_DIST_POST",
    "CAND_PARTY",
]


def _required(value: str | None, field: str, row_number: int) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        raise ValueError(f"Row {row_number}: {field} is blank.")
    return cleaned


def _clean(value: str | None) -> str:
    return (value or "").strip()


def _parse_timestamp(
    value: str | None, field: str, row_number: int, *, required: bool = True
) -> str | None:
    cleaned = _clean(value)
    if not cleaned:
        if required:
            raise ValueError(f"Row {row_number}: {field} is blank.")
        return None
    try:
        parsed = datetime.strptime(cleaned, "%m/%d/%Y %H:%M")
    except ValueError as exc:
        raise ValueError(
            f"Row {row_number}: invalid {field} timestamp {cleaned!r}."
        ) from exc
    return parsed.isoformat(sep=" ", timespec="minutes")


def _load_rows(csv_path: Path) -> tuple[list[tuple], list[tuple], dict[str, int]]:
    statement_ids: dict[tuple[str | None, ...], int] = {}
    statements: list[tuple] = []
    people: dict[tuple[int, str, str], list[object]] = {}
    committee_ids: set[str] = set()
    counts: Counter[str] = Counter()

    with csv_path.open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames != EXPECTED_HEADERS:
            raise ValueError(
                "Statement CSV headers do not match the expected Oregon schema. "
                f"Expected {EXPECTED_HEADERS!r}; found {reader.fieldnames!r}."
            )

        for row_number, row in enumerate(reader, start=2):
            counts["source_rows"] += 1
            if None in row or any(row.get(header) is None for header in EXPECTED_HEADERS):
                raise ValueError(f"Row {row_number}: malformed CSV column count.")

            committee_id = _required(
                row["COMMITTEE_ID"], "COMMITTEE_ID", row_number
            )
            if not committee_id.isdigit():
                raise ValueError(
                    f"Row {row_number}: COMMITTEE_ID must contain only digits."
                )
            committee_ids.add(committee_id)

            effective_at = _parse_timestamp(
                row["EFFCTIVE_DATE"], "EFFCTIVE_DATE", row_number
            )
            expiration_at = _parse_timestamp(
                row["EXPIRATION_DATE"],
                "EXPIRATION_DATE",
                row_number,
                required=False,
            )
            statement_key = (
                committee_id,
                _required(row["COMMITEE_NAME"], "COMMITEE_NAME", row_number),
                _required(row["COMMITTEE_TYPE"], "COMMITTEE_TYPE", row_number),
                _required(row["STATUS"], "STATUS", row_number),
                _required(row["STATEMENT_TYPE"], "STATEMENT_TYPE", row_number),
                effective_at,
                expiration_at,
                _clean(row["ELECTION"]),
                _clean(row["OFF_DIST_POST"]),
                _clean(row["CAND_PARTY"]),
            )
            statement_id = statement_ids.get(statement_key)
            if statement_id is None:
                statement_id = len(statements) + 1
                statement_ids[statement_key] = statement_id
                statements.append(
                    (statement_id, *statement_key, csv_path.name, row_number)
                )

            person_name = _required(row["NAME"], "NAME", row_number)
            role = _required(row["ROLE"], "ROLE", row_number)
            person_key = (statement_id, person_name, role)
            if person_key in people:
                people[person_key][5] += 1
                counts["duplicate_rows_skipped"] += 1
            else:
                people[person_key] = [
                    statement_id,
                    person_name,
                    person_name.lower(),
                    role,
                    row_number,
                    1,
                ]

    if not statements:
        raise ValueError("Statement CSV contains no data rows.")

    active_committees = {
        statement[1] for statement in statements if statement[7] is None
    }
    expiration_before_effective = sum(
        1
        for statement in statements
        if statement[7] is not None and statement[7] < statement[6]
    )
    stats = {
        "source_rows": counts["source_rows"],
        "statements": len(statements),
        "people": len(people),
        "duplicate_rows_skipped": counts["duplicate_rows_skipped"],
        "expiration_before_effective": expiration_before_effective,
        "distinct_committees": len(committee_ids),
        "active_committees": len(active_committees),
    }
    return statements, [tuple(value) for value in people.values()], stats


def import_statements_of_organization(
    conn: sqlite3.Connection, csv_path: str | Path
) -> dict[str, object]:
    """Validate and replace the rebuildable Statement of Organization tables."""

    csv_path = Path(csv_path).resolve()
    if not csv_path.is_file():
        raise FileNotFoundError(f"Statement CSV not found: {csv_path}")

    statements, people, stats = _load_rows(csv_path)
    try:
        conn.executescript(
            """
            BEGIN IMMEDIATE;

            DROP VIEW IF EXISTS v_current_committee_statements;
            DROP VIEW IF EXISTS v_committee_statement_history;
            DROP TABLE IF EXISTS committee_statement_people;
            DROP TABLE IF EXISTS committee_statements;

            CREATE TABLE committee_statements (
                statement_id INTEGER PRIMARY KEY,
                committee_id TEXT NOT NULL,
                committee_name TEXT NOT NULL,
                committee_type TEXT NOT NULL,
                status TEXT NOT NULL,
                statement_type TEXT NOT NULL,
                effective_at TEXT NOT NULL,
                expiration_at TEXT,
                election TEXT,
                office_district_position TEXT,
                candidate_party TEXT,
                source_filename TEXT NOT NULL,
                source_first_row_number INTEGER NOT NULL
            );

            CREATE TABLE committee_statement_people (
                statement_person_id INTEGER PRIMARY KEY,
                statement_id INTEGER NOT NULL
                    REFERENCES committee_statements(statement_id) ON DELETE CASCADE,
                person_name TEXT NOT NULL,
                person_name_norm TEXT NOT NULL,
                role TEXT NOT NULL,
                source_first_row_number INTEGER NOT NULL,
                source_occurrences INTEGER NOT NULL,
                UNIQUE (statement_id, person_name, role)
            );

            CREATE INDEX idx_committee_statements_committee_effective
                ON committee_statements(committee_id, effective_at, expiration_at);
            CREATE INDEX idx_committee_statements_type_effective
                ON committee_statements(statement_type, effective_at);
            CREATE INDEX idx_statement_people_person
                ON committee_statement_people(person_name_norm, role, statement_id);
            CREATE INDEX idx_statement_people_statement
                ON committee_statement_people(statement_id, role);

            CREATE VIEW v_current_committee_statements AS
            SELECT *
            FROM committee_statements
            WHERE expiration_at IS NULL;

            CREATE VIEW v_committee_statement_history AS
            SELECT
                s.statement_id,
                s.committee_id,
                s.committee_name,
                s.committee_type,
                s.status,
                s.statement_type,
                s.effective_at,
                s.expiration_at,
                s.election,
                s.office_district_position,
                s.candidate_party,
                p.person_name,
                p.person_name_norm,
                p.role,
                p.source_occurrences,
                s.source_filename
            FROM committee_statements AS s
            JOIN committee_statement_people AS p
              ON p.statement_id = s.statement_id;

            CREATE TABLE IF NOT EXISTS cfor_data_imports (
                dataset_name TEXT PRIMARY KEY,
                source_filename TEXT NOT NULL,
                source_url TEXT,
                imported_at TEXT NOT NULL,
                source_row_count INTEGER NOT NULL,
                coverage_start TEXT,
                coverage_end TEXT,
                notes TEXT
            );
            """
        )
        conn.executemany(
            """
            INSERT INTO committee_statements (
                statement_id, committee_id, committee_name, committee_type,
                status, statement_type, effective_at, expiration_at, election,
                office_district_position, candidate_party, source_filename,
                source_first_row_number
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            statements,
        )
        conn.executemany(
            """
            INSERT INTO committee_statement_people (
                statement_id, person_name, person_name_norm, role,
                source_first_row_number, source_occurrences
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            people,
        )
        coverage = conn.execute(
            "SELECT MIN(effective_at), MAX(effective_at) FROM committee_statements"
        ).fetchone()
        has_filers = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='filers'"
        ).fetchone()
        matched_filers = None
        if has_filers:
            matched_filers = conn.execute(
                """
                SELECT COUNT(DISTINCT s.committee_id)
                FROM committee_statements AS s
                JOIN filers AS f ON f.filer_id = s.committee_id
                """
            ).fetchone()[0]

        notes = (
            "Approved Statement of Organization snapshots and named roles from an "
            "Oregon Secretary of State public-records extract. Exact duplicate role "
            f"rows skipped: {stats['duplicate_rows_skipped']}; statement records with "
            "expiration before effective time: "
            f"{stats['expiration_before_effective']}. Effective timestamps do not "
            "establish when an underlying reportable change occurred."
        )
        conn.execute(
            """
            INSERT OR REPLACE INTO cfor_data_imports (
                dataset_name, source_filename, source_url, imported_at,
                source_row_count, coverage_start, coverage_end, notes
            ) VALUES (?, ?, NULL, STRFTIME('%Y-%m-%dT%H:%M:%SZ', 'now'), ?, ?, ?, ?)
            """,
            (
                DATASET_NAME,
                csv_path.name,
                stats["source_rows"],
                coverage[0],
                coverage[1],
                notes,
            ),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return {
        **stats,
        "matched_filers": matched_filers,
        "coverage_start": coverage[0],
        "coverage_end": coverage[1],
        "source_file": csv_path.name,
    }
