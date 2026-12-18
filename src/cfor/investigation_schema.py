"""Derived database objects used by CFOR's investigation features.

New databases use ``v_transactions_analysis`` so deleted, superseded, and
non-complete source rows do not enter investigative totals.  Legacy databases
that only have ``transactions`` remain supported through a conservative
current-version approximation.  Source relations remain untouched; everything
created here is rebuildable.
"""

from __future__ import annotations

import sqlite3


SCHEMA_VERSION = 3
FEATURE_NAME = "committee_money_flow"


def resolve_transaction_analysis_source(conn: sqlite3.Connection) -> str:
    """Return the preferred transaction relation available in ``conn``.

    SQLite views and tables are both valid inputs.  The legacy fallback is
    intentionally second so a new database can never accidentally build from
    the broader compatibility view named ``transactions``.
    """

    for relation_name in ("v_transactions_analysis", "transactions"):
        relation = conn.execute(
            """
            SELECT 1
            FROM sqlite_master
            WHERE type IN ('table', 'view') AND name = ?
            """,
            (relation_name,),
        ).fetchone()
        if relation is not None:
            return relation_name
    raise RuntimeError(
        "Database is missing v_transactions_analysis and the legacy "
        "transactions relation."
    )


def _scoped_transaction_sql(conn: sqlite3.Connection) -> tuple[str, str]:
    """Return ``(relation_name, SQL)`` for investigation-safe transactions."""

    relation_name = resolve_transaction_analysis_source(conn)
    if relation_name == "v_transactions_analysis":
        return relation_name, 'SELECT * FROM "v_transactions_analysis"'

    # Older databases have no explicit lifecycle-scope views. Rank the whole
    # chain before excluding a terminal deletion; filtering first would revive
    # the preceding version of a deleted transaction.
    return relation_name, """
        SELECT *
        FROM (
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
                            WHEN TRIM(COALESCE(t.TRAN_ID, '')) <> ''
                            THEN CAST(t.TRAN_ID AS INTEGER)
                            ELSE -1
                        END DESC,
                        COALESCE(t.filed_date_iso, '') DESC,
                        t.source_line_number DESC
                ) AS cfor_version_rank
            FROM "transactions" AS t
        ) AS legacy_ranked
        WHERE cfor_version_rank = 1
          AND LOWER(TRIM(COALESCE(TRAN_STATUS, ''))) <> 'deleted'
    """


def create_investigation_tables(conn: sqlite3.Connection) -> dict[str, int]:
    """Build the canonical committee-money ledger and filing-person clues."""

    _analysis_source, scoped_transaction_sql = _scoped_transaction_sql(conn)
    has_statement_history = conn.execute(
        """
        SELECT 1
        FROM sqlite_master
        WHERE type = 'table' AND name = 'committee_statement_people'
        """
    ).fetchone() is not None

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

    conn.execute(
        f"""
        WITH scoped_transactions AS (
            {scoped_transaction_sql}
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
        FROM scoped_transactions
        WHERE NULLIF(TRIM(FILER_ID), '') IS NOT NULL
          AND NULLIF(TRIM(CONTRIBUTOR_PAYEE_COMMITTEE_ID), '') IS NOT NULL
          AND transaction_direction IN ('money_in', 'money_out')
          AND tran_date_iso IS NOT NULL
          AND amount_num > 0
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

        CREATE TABLE committee_filing_people (
            filing_person_id INTEGER PRIMARY KEY,
            committee_id TEXT NOT NULL,
            committee_name TEXT,
            person_name TEXT NOT NULL,
            person_name_norm TEXT NOT NULL,
            relationship_type TEXT NOT NULL,
            relationship_detail TEXT,
            source_type TEXT NOT NULL,
            first_transaction_date TEXT NOT NULL,
            last_transaction_date TEXT NOT NULL,
            filing_record_count INTEGER NOT NULL
        );

        INSERT INTO committee_filing_people (
            committee_id,
            committee_name,
            person_name,
            person_name_norm,
            relationship_type,
            relationship_detail,
            source_type,
            first_transaction_date,
            last_transaction_date,
            filing_record_count
        )
        WITH scoped_transactions AS (
            {scoped_transaction_sql}
        ),
        filing_relationships AS (
            SELECT
                FILER_ID AS committee_id,
                FILER AS committee_name,
                ATTEST_BY_NAME AS person_name,
                LOWER(TRIM(ATTEST_BY_NAME)) AS person_name_norm,
                'attester' AS relationship_type,
                tran_date_iso
            FROM scoped_transactions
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
            FROM scoped_transactions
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
            relationship_type AS relationship_detail,
            'transaction' AS source_type,
            MIN(tran_date_iso) AS first_transaction_date,
            MAX(tran_date_iso) AS last_transaction_date,
            COUNT(*) AS filing_record_count
        FROM filing_relationships
        GROUP BY committee_id, person_name_norm, relationship_type;
        """.format(scoped_transaction_sql=scoped_transaction_sql)
    )

    if has_statement_history:
        conn.execute(
            """
            INSERT INTO committee_filing_people (
                committee_id,
                committee_name,
                person_name,
                person_name_norm,
                relationship_type,
                relationship_detail,
                source_type,
                first_transaction_date,
                last_transaction_date,
                filing_record_count
            )
            SELECT
                s.committee_id,
                s.committee_name,
                p.person_name,
                p.person_name_norm,
                'statement_role',
                p.role,
                'statement_of_organization',
                DATE(s.effective_at),
                CASE
                    WHEN s.expiration_at IS NULL THEN '9999-12-31'
                    WHEN DATE(s.expiration_at) < DATE(s.effective_at)
                        THEN DATE(s.effective_at)
                    ELSE DATE(s.expiration_at)
                END,
                p.source_occurrences
            FROM committee_statements AS s
            JOIN committee_statement_people AS p
              ON p.statement_id = s.statement_id
            """
        )

    conn.executescript(
        """
        CREATE INDEX idx_filing_people_committee
            ON committee_filing_people(
                committee_id, relationship_type, first_transaction_date,
                last_transaction_date
            );
        CREATE INDEX idx_filing_people_person
            ON committee_filing_people(
                person_name_norm, relationship_type, committee_id
            );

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

    source_rows = conn.execute(
        f"SELECT COUNT(*) FROM ({scoped_transaction_sql}) AS scoped_transactions"
    ).fetchone()[0]
    observation_rows = conn.execute(
        "SELECT COUNT(*) FROM committee_money_edges"
    ).fetchone()[0]
    canonical_rows = conn.execute(
        "SELECT COUNT(*) FROM v_committee_money_edges"
    ).fetchone()[0]
    filing_people_rows = conn.execute(
        "SELECT COUNT(*) FROM committee_filing_people"
    ).fetchone()[0]
    statement_people_rows = conn.execute(
        """
        SELECT COUNT(*)
        FROM committee_filing_people
        WHERE source_type = 'statement_of_organization'
        """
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
        "statement_person_relationships": statement_people_rows,
    }
