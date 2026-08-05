"""Derived database objects used by CFOR's investigation features.

The source ``transactions`` table remains untouched.  Everything created here
is rebuildable from that table so an investigation-data upgrade can be safely
rerun after a new Oregon campaign-finance export is imported.
"""

from __future__ import annotations

import sqlite3


SCHEMA_VERSION = 1
FEATURE_NAME = "committee_money_flow"


def create_investigation_tables(conn: sqlite3.Connection) -> dict[str, int]:
    """Build the canonical committee-money ledger and filing-person clues."""

    conn.executescript(
        """
        DROP VIEW IF EXISTS v_committee_money_edges;
        DROP TABLE IF EXISTS committee_money_edges;
        DROP TABLE IF EXISTS committee_filing_people;

        CREATE TABLE committee_money_edges (
            edge_id INTEGER PRIMARY KEY,
            transaction_id TEXT NOT NULL,
            original_id TEXT,
            transaction_status TEXT,
            transaction_date TEXT NOT NULL,
            filed_date TEXT,
            source_committee_id TEXT NOT NULL,
            source_committee_name TEXT,
            target_committee_id TEXT NOT NULL,
            target_committee_name TEXT,
            amount REAL NOT NULL,
            subtype TEXT,
            reporter_committee_id TEXT NOT NULL,
            reporter_committee_name TEXT,
            reporter_role TEXT NOT NULL CHECK (reporter_role IN ('source', 'target')),
            attested_by_name TEXT,
            filed_by_name TEXT,
            source_line_number INTEGER
        );
        """
    )

    # ORESTAR exports retain the current row for amended transactions.  In the
    # rare case that an ORIGINAL_ID occurs more than once in an export, the
    # highest/newest transaction row is the best available current version.
    conn.execute(
        """
        WITH ranked AS (
            SELECT
                t.*,
                ROW_NUMBER() OVER (
                    PARTITION BY COALESCE(
                        NULLIF(TRIM(t.ORIGINAL_ID), ''),
                        NULLIF(TRIM(t.TRAN_ID), ''),
                        'source-line-' || t.source_line_number
                    )
                    ORDER BY
                        CASE
                            WHEN TRIM(t.TRAN_ID) <> ''
                            THEN CAST(t.TRAN_ID AS INTEGER)
                            ELSE -1
                        END DESC,
                        COALESCE(t.filed_date_iso, '') DESC,
                        t.source_line_number DESC
                ) AS version_rank
            FROM transactions AS t
            WHERE NULLIF(TRIM(t.FILER_ID), '') IS NOT NULL
              AND NULLIF(TRIM(t.CONTRIBUTOR_PAYEE_COMMITTEE_ID), '') IS NOT NULL
              AND t.transaction_direction IN ('money_in', 'money_out')
              AND t.tran_date_iso IS NOT NULL
              AND t.amount_num > 0
        )
        INSERT INTO committee_money_edges (
            transaction_id,
            original_id,
            transaction_status,
            transaction_date,
            filed_date,
            source_committee_id,
            source_committee_name,
            target_committee_id,
            target_committee_name,
            amount,
            subtype,
            reporter_committee_id,
            reporter_committee_name,
            reporter_role,
            attested_by_name,
            filed_by_name,
            source_line_number
        )
        SELECT
            TRAN_ID,
            ORIGINAL_ID,
            TRAN_STATUS,
            tran_date_iso,
            filed_date_iso,
            CASE
                WHEN transaction_direction = 'money_out' THEN FILER_ID
                ELSE CONTRIBUTOR_PAYEE_COMMITTEE_ID
            END,
            CASE
                WHEN transaction_direction = 'money_out' THEN FILER
                ELSE CONTRIBUTOR_PAYEE
            END,
            CASE
                WHEN transaction_direction = 'money_out' THEN CONTRIBUTOR_PAYEE_COMMITTEE_ID
                ELSE FILER_ID
            END,
            CASE
                WHEN transaction_direction = 'money_out' THEN CONTRIBUTOR_PAYEE
                ELSE FILER
            END,
            amount_num,
            SUBTYPE,
            FILER_ID,
            FILER,
            CASE
                WHEN transaction_direction = 'money_out' THEN 'source'
                ELSE 'target'
            END,
            ATTEST_BY_NAME,
            FILED_BY_NAME,
            source_line_number
        FROM ranked
        WHERE version_rank = 1
          AND FILER_ID <> CONTRIBUTOR_PAYEE_COMMITTEE_ID
        """
    )

    conn.executescript(
        """
        CREATE INDEX idx_money_edges_source_date
            ON committee_money_edges(source_committee_id, transaction_date);
        CREATE INDEX idx_money_edges_target_date
            ON committee_money_edges(target_committee_id, transaction_date);
        CREATE INDEX idx_money_edges_pair_date_amount
            ON committee_money_edges(
                source_committee_id,
                target_committee_id,
                transaction_date,
                amount
            );
        CREATE INDEX idx_money_edges_reporter
            ON committee_money_edges(reporter_committee_id, reporter_role);
        CREATE INDEX idx_money_edges_original_id
            ON committee_money_edges(original_id);

        CREATE TABLE committee_filing_people AS
        WITH filing_relationships AS (
            SELECT
                FILER_ID AS committee_id,
                FILER AS committee_name,
                ATTEST_BY_NAME AS person_name,
                LOWER(TRIM(ATTEST_BY_NAME)) AS person_name_norm,
                'attester' AS relationship_type,
                tran_date_iso
            FROM transactions
            WHERE NULLIF(TRIM(FILER_ID), '') IS NOT NULL
              AND NULLIF(TRIM(ATTEST_BY_NAME), '') IS NOT NULL

            UNION ALL

            SELECT
                FILER_ID,
                FILER,
                FILED_BY_NAME,
                LOWER(TRIM(FILED_BY_NAME)),
                'filed_by',
                tran_date_iso
            FROM transactions
            WHERE NULLIF(TRIM(FILER_ID), '') IS NOT NULL
              AND NULLIF(TRIM(FILED_BY_NAME), '') IS NOT NULL
              AND LOWER(TRIM(FILED_BY_NAME)) <> LOWER(TRIM(COALESCE(ATTEST_BY_NAME, '')))
        )
        SELECT
            committee_id,
            MAX(committee_name) AS committee_name,
            MAX(person_name) AS person_name,
            person_name_norm,
            relationship_type,
            MIN(tran_date_iso) AS first_transaction_date,
            MAX(tran_date_iso) AS last_transaction_date,
            COUNT(*) AS filing_record_count
        FROM filing_relationships
        GROUP BY committee_id, person_name_norm, relationship_type;

        CREATE INDEX idx_filing_people_committee
            ON committee_filing_people(committee_id, relationship_type);
        CREATE INDEX idx_filing_people_person
            ON committee_filing_people(person_name_norm, relationship_type, committee_id);

        CREATE VIEW v_committee_money_edges AS
        SELECT
            e.*,
            CASE WHEN EXISTS (
                SELECT 1
                FROM committee_money_edges AS counterpart
                WHERE counterpart.source_committee_id = e.source_committee_id
                  AND counterpart.target_committee_id = e.target_committee_id
                  AND counterpart.transaction_date = e.transaction_date
                  AND ABS(counterpart.amount - e.amount) < 0.005
                  AND counterpart.reporter_role <> e.reporter_role
            ) THEN 1 ELSE 0 END AS corroborated_by_other_committee
        FROM committee_money_edges AS e
        WHERE e.reporter_role = 'source'
           OR NOT EXISTS (
                SELECT 1
                FROM committee_money_edges AS sender_report
                WHERE sender_report.source_committee_id = e.source_committee_id
                  AND sender_report.target_committee_id = e.target_committee_id
                  AND sender_report.transaction_date = e.transaction_date
                  AND ABS(sender_report.amount - e.amount) < 0.005
                  AND sender_report.reporter_role = 'source'
           );

        CREATE TABLE IF NOT EXISTS cfor_derived_features (
            feature_name TEXT PRIMARY KEY,
            schema_version INTEGER NOT NULL,
            built_at TEXT NOT NULL,
            source_row_count INTEGER NOT NULL,
            derived_row_count INTEGER NOT NULL
        );
        """
    )

    source_rows = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    observation_rows = conn.execute(
        "SELECT COUNT(*) FROM committee_money_edges"
    ).fetchone()[0]
    canonical_rows = conn.execute(
        "SELECT COUNT(*) FROM v_committee_money_edges"
    ).fetchone()[0]
    filing_people_rows = conn.execute(
        "SELECT COUNT(*) FROM committee_filing_people"
    ).fetchone()[0]

    conn.execute(
        """
        INSERT OR REPLACE INTO cfor_derived_features (
            feature_name,
            schema_version,
            built_at,
            source_row_count,
            derived_row_count
        ) VALUES (?, ?, STRFTIME('%Y-%m-%dT%H:%M:%SZ', 'now'), ?, ?)
        """,
        (FEATURE_NAME, SCHEMA_VERSION, source_rows, canonical_rows),
    )
    conn.commit()

    return {
        "source_rows": source_rows,
        "money_flow_observations": observation_rows,
        "canonical_money_edges": canonical_rows,
        "filing_person_relationships": filing_people_rows,
    }

