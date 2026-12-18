from contextlib import closing
import sqlite3

import pytest

from cfor import common
from cfor.queries import (
    entity_summary,
    filer_lookup,
    filer_money_flow_summary,
    filer_summary,
    filer_year_summary,
)
from cfor.queries._limits import row_limit


@pytest.fixture
def summaries(tmp_path, monkeypatch):
    path = tmp_path / "summaries.db"
    monkeypatch.setattr(common, "DB_PATH", path)
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript(
            """
            CREATE TABLE transactions_all (
                FILER_ID TEXT, FILER TEXT, tran_date_iso TEXT, filed_date_iso TEXT,
                TRAN_ID TEXT, SUBTYPE TEXT, amount_num REAL,
                is_default_visible INTEGER, is_active_current INTEGER
            );
            CREATE INDEX by_date ON transactions_all(FILER_ID, tran_date_iso);
            INSERT INTO transactions_all VALUES
                ('1','Past',     '2023-12-31', NULL, '1', 'Cash Contribution', 20, 1, 1),
                ('1','January',  '2024-01-01', '2025-01-01', '1', 'Cash Contribution', 1000, 1, 1),
                ('1','Undated',  '2024-12-31', NULL, '99', 'Cash Expenditure', 2, 1, 1),
                ('1','Midnight', '2024-12-31', '2024-12-31', '99', 'Cash Expenditure', 3, 1, 1),
                ('1','Evening',  '2024-12-31', '2024-12-31 18:00', '9', 'Cash Contribution', 1.25, 1, 1),
                ('1','Same day', '2024-12-31', '2024-12-31 18:00', '10', 'Cash Expenditure', 4, 1, 1),
                ('1','Pending',  '2024-12-31', '2024-12-31 19:00', '1', 'Cash Contribution', 30, 0, 1),
                ('1','Deleted',  '2024-12-31', '2024-12-31 20:00', '1', 'Cash Contribution', 50, 0, 0),
                ('1','Later',    '2025-01-01', NULL, '1', 'Cash Contribution', NULL, 1, 1),
                ('1','No date',  NULL, NULL, '1', 'Cash Contribution', 90, 1, 1),
                (NULL,'No ID',   '2025-12-31', NULL, '1', 'Cash Expenditure', 10, 1, 1);
            CREATE VIEW transactions AS
                SELECT *, LOWER(FILER) AS filer_norm, FILER AS CONTRIBUTOR_PAYEE,
                       'money_in' AS transaction_direction
                FROM transactions_all WHERE is_default_visible = 1;
            CREATE VIEW transactions_non_deleted AS
                SELECT * FROM transactions_all WHERE is_active_current = 1;
            CREATE TABLE filers (
                filer_id TEXT, filer TEXT, filer_norm TEXT, transaction_count INTEGER,
                first_tran_date TEXT, last_tran_date TEXT, total_money_in REAL, total_money_out REAL
            );
            INSERT INTO filers VALUES
                ('1','Team A','team a',2,NULL,NULL,10,2),
                ('2','Team B','team b',3,NULL,NULL,10,4),
                ('3','Team C','team c',1,NULL,NULL,10,8);
            CREATE VIEW entities AS SELECT
                filer_norm AS entity_name_norm, filer AS contributor_payee, NULL AS book_type,
                transaction_count, first_tran_date, last_tran_date, total_money_out AS total_amount,
                NULL AS emp_name, NULL AS occupation, NULL AS city_norm, NULL AS state_norm,
                NULL AS zip5, NULL AS address_full_norm, NULL AS addr_house_number,
                NULL AS addr_street_name, NULL AS addr_street_type
            FROM filers;
            """
        )


@pytest.mark.parametrize("scope,name,count,total", [
    ("default", "Evening", "5", "1,001.25"),
    ("non_deleted", "Pending", "6", "1,031.25"),
    ("all", "Deleted", "7", "1,081.25"),
])
def test_yearly_latest_name_and_aggregation(summaries, scope, name, count, total):
    form = {"filer_ids": "1", "min_year": "2024", "record_scope": scope}
    headers, (row,) = filer_year_summary.run(form)
    assert row[:6] == ("1", name, "2024", count, total, "9.00")
    assert row[6:] == ("0.00",) * (len(headers) - 6)


def test_yearly_filtering_and_nulls(summaries):
    form = {"min_year": "2025", "max_year": "2024"}
    where, params = filer_year_summary._build_base_filters(form)
    assert "SUBSTR" not in where
    assert params == ["2024", "2026"]
    _, rows = filer_year_summary.run(form)
    assert [r[:3] for r in rows] == [
        (None, None, "2025"), ("1", "Evening", "2024"), ("1", "Later", "2025")
    ]
    assert rows[-1][4] is None
    _, (filtered,) = filer_year_summary.run({"max_year": "2024", "filer_name": "JANUARY"})
    assert filtered[:5] == ("1", "January", "2024", "1", "1,000.00")


def test_unfiltered_yearly_batches_match_unindexed_query(summaries, monkeypatch):
    with closing(sqlite3.connect(common.DB_PATH)) as conn:
        conn.executemany(
            "INSERT INTO transactions_all VALUES "
            "(?, 'Example', '2025-01-01', NULL, '1', 'Cash Expenditure', 1, ?, ?)",
            [(str(i), i % 2, int(i % 3 != 0)) for i in range(2, 90)],
        )
        conn.commit()

    forms = [{"record_scope": scope} for scope in ("default", "non_deleted", "all")]
    expected = [filer_year_summary.run(form)[1] for form in forms]
    with closing(sqlite3.connect(common.DB_PATH)) as conn:
        conn.execute("CREATE INDEX idx_filer_id ON transactions_all(FILER_ID)")

    for form, rows in zip(forms, expected):
        assert list(filer_year_summary.export_rows(form)) == rows
        assert filer_year_summary.preview(form, 33)[1] == rows[:33]
        assert rows[0][:2] == (None, None)

    statements = []
    reader = common.connect_ro()
    reader.set_trace_callback(statements.append)
    monkeypatch.setattr(filer_year_summary, "connect_ro", lambda: reader)
    assert filer_year_summary.preview({}, 2)[1] == expected[0][:2]
    assert sum("FILER_ID BETWEEN" in sql for sql in statements) == 1


@pytest.mark.parametrize("module,form", [
    (filer_lookup, {"filer_name": "team"}),
    (filer_summary, {}),
    (filer_money_flow_summary, {"filer_ids": "1"}),
    (filer_year_summary, {"filer_ids": "1"}),
    (entity_summary, {}),
])
def test_preview_and_streaming_export_respect_distinct_limits(summaries, module, form):
    headers, rows = module.run(form)
    assert len(rows) >= 3
    bounded = {**form, "max_rows": "2"}
    assert module.preview(bounded, 1) == (headers, rows[:1])
    assert module.preview(bounded, 10) == (headers, rows[:2])
    exported = module.export_rows(bounded)
    assert iter(exported) is exported
    assert list(exported) == rows[:2]


def test_interrupted_export_closes_connection(summaries, monkeypatch):
    conn = common.connect_ro()
    monkeypatch.setattr(filer_summary, "connect_ro", lambda: conn)
    exported = filer_summary.export_rows({})
    assert next(exported) == ("2", "Team B", "3", None, None, "10.00", "4.00", "6.00")
    exported.close()
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")


def test_limit_matches_module_defaults_and_caps():
    assert row_limit({"max_rows": "bad"}, default=100000) == 100000
    assert row_limit({"max_rows": "0"}) == 5000
    assert row_limit({"max_rows": "0"}, zero_as_default=False) == 1
    assert row_limit({"max_rows": "-10"}) == 1
    assert row_limit({"max_rows": "9999999"}) == 1048000
    assert row_limit({"max_rows": "9999999"}, maximum=100000) == 100000
