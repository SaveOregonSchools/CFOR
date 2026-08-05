"""Import Oregon campaign-finance penalty notices into the CFOR database."""

from __future__ import annotations

import csv
import sqlite3
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path


DATASET_NAME = "oregon_campaign_finance_penalty_notices"
SOURCE_URL = (
    "https://data.oregon.gov/Administrative/"
    "Campaign-Finance-Penalty-Notices/fku5-vh2b"
)
EXPECTED_HEADERS = [
    "Case #",
    "Filer Name",
    "Filer ID",
    "Violation",
    "Penalty",
    "Status",
    "Final Order Issue Date",
    "Violation Month",
    "Violation Year",
]


def _required(value: str | None, field: str, row_number: int) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        raise ValueError(f"Row {row_number}: {field} is blank.")
    return cleaned


def _parse_date(value: str, row_number: int) -> str:
    try:
        return datetime.strptime(value, "%m/%d/%Y").date().isoformat()
    except ValueError as exc:
        raise ValueError(
            f"Row {row_number}: invalid Final Order Issue Date {value!r}."
        ) from exc


def _parse_amount(value: str, row_number: int) -> float:
    cleaned = value.replace("$", "").replace(",", "").strip()
    try:
        amount = Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError(f"Row {row_number}: invalid Penalty {value!r}.") from exc
    if amount < 0:
        raise ValueError(f"Row {row_number}: Penalty cannot be negative.")
    return float(amount)


def _load_rows(csv_path: Path) -> list[tuple]:
    with csv_path.open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames != EXPECTED_HEADERS:
            raise ValueError(
                "Penalty CSV headers do not match the expected Oregon Open Data "
                f"schema. Expected {EXPECTED_HEADERS!r}; found {reader.fieldnames!r}."
            )

        rows = []
        seen_cases: set[str] = set()
        for row_number, row in enumerate(reader, start=2):
            case_number = _required(row["Case #"], "Case #", row_number)
            if case_number in seen_cases:
                raise ValueError(f"Row {row_number}: duplicate Case # {case_number}.")
            seen_cases.add(case_number)

            filer_id = _required(row["Filer ID"], "Filer ID", row_number)
            if not filer_id.isdigit():
                raise ValueError(f"Row {row_number}: Filer ID must contain only digits.")

            violation_year = _required(
                row["Violation Year"], "Violation Year", row_number
            )
            if not violation_year.isdigit():
                raise ValueError(
                    f"Row {row_number}: Violation Year must contain only digits."
                )

            rows.append(
                (
                    case_number,
                    _required(row["Filer Name"], "Filer Name", row_number),
                    filer_id,
                    _required(row["Violation"], "Violation", row_number),
                    _parse_amount(
                        _required(row["Penalty"], "Penalty", row_number), row_number
                    ),
                    _required(row["Status"], "Status", row_number),
                    _parse_date(
                        _required(
                            row["Final Order Issue Date"],
                            "Final Order Issue Date",
                            row_number,
                        ),
                        row_number,
                    ),
                    _required(
                        row["Violation Month"], "Violation Month", row_number
                    ),
                    int(violation_year),
                    csv_path.name,
                )
            )
    return rows


def import_penalty_notices(
    conn: sqlite3.Connection, csv_path: str | Path
) -> dict[str, object]:
    """Validate and replace the rebuildable penalty-notice table."""

    csv_path = Path(csv_path).resolve()
    if not csv_path.is_file():
        raise FileNotFoundError(f"Penalty CSV not found: {csv_path}")
    rows = _load_rows(csv_path)
    if not rows:
        raise ValueError("Penalty CSV contains no data rows.")

    try:
        conn.executescript(
            """
            BEGIN IMMEDIATE;

            DROP TABLE IF EXISTS campaign_finance_penalties;

            CREATE TABLE campaign_finance_penalties (
                case_number TEXT PRIMARY KEY,
                filer_name TEXT NOT NULL,
                filer_id TEXT NOT NULL,
                violation TEXT NOT NULL,
                penalty_amount REAL NOT NULL,
                status TEXT NOT NULL,
                final_order_date TEXT NOT NULL,
                violation_month TEXT NOT NULL,
                violation_year INTEGER NOT NULL,
                source_filename TEXT NOT NULL,
                imported_at TEXT NOT NULL
                    DEFAULT (STRFTIME('%Y-%m-%dT%H:%M:%SZ', 'now'))
            );

            CREATE INDEX idx_penalties_filer_date
                ON campaign_finance_penalties(filer_id, final_order_date);
            CREATE INDEX idx_penalties_status
                ON campaign_finance_penalties(status, final_order_date);
            CREATE INDEX idx_penalties_violation_year
                ON campaign_finance_penalties(violation_year, violation);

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
            INSERT INTO campaign_finance_penalties (
                case_number,
                filer_name,
                filer_id,
                violation,
                penalty_amount,
                status,
                final_order_date,
                violation_month,
                violation_year,
                source_filename
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        coverage = conn.execute(
            """
            SELECT MIN(final_order_date), MAX(final_order_date)
            FROM campaign_finance_penalties
            """
        ).fetchone()
        has_filers = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='filers'"
        ).fetchone()
        if has_filers:
            matched_filers = conn.execute(
                """
                SELECT COUNT(DISTINCT p.filer_id)
                FROM campaign_finance_penalties AS p
                JOIN filers AS f ON f.filer_id = p.filer_id
                """
            ).fetchone()[0]
        else:
            matched_filers = None
        conn.execute(
            """
            INSERT OR REPLACE INTO cfor_data_imports (
                dataset_name,
                source_filename,
                source_url,
                imported_at,
                source_row_count,
                coverage_start,
                coverage_end,
                notes
            ) VALUES (?, ?, ?, STRFTIME('%Y-%m-%dT%H:%M:%SZ', 'now'), ?, ?, ?, ?)
            """,
            (
                DATASET_NAME,
                csv_path.name,
                SOURCE_URL,
                len(rows),
                coverage[0],
                coverage[1],
                "Final-order cases for late and/or insufficient transaction filings; "
                "dataset begins in January 2023 and is updated monthly by Oregon.",
            ),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return {
        "rows": len(rows),
        "distinct_filers": len({row[2] for row in rows}),
        "matched_filers": matched_filers,
        "coverage_start": coverage[0],
        "coverage_end": coverage[1],
        "penalty_total": round(sum(row[4] for row in rows), 2),
        "source_file": csv_path.name,
    }
