import argparse
import sqlite3
import time
from pathlib import Path


INDEXES = [
    # Contributor/payee search
    ("idx_transactions_contrib_norm", ("contributor_payee_norm",)),
    ("idx_transactions_contrib_name_norm", ("contributor_payee_name_norm",)),
    (
        "idx_transactions_contrib_filer_date",
        ("contributor_payee_name_norm", "FILER_ID", "tran_date_iso"),
    ),
    (
        "idx_transactions_contrib_state_zip",
        ("contributor_payee_name_norm", "state_norm", "zip5"),
    ),
    # Address search
    ("idx_transactions_address_house", ("addr_house_number",)),
    ("idx_transactions_address_street", ("addr_street_name",)),
    ("idx_transactions_address_zip", ("zip5",)),
    ("idx_transactions_address_city_state", ("city_norm", "state_norm")),
    # Date + amount
    ("idx_transactions_date", ("tran_date_iso",)),
    ("idx_transactions_amount", ("amount_num",)),
    # Changed/amended transactions
    ("idx_transactions_original_id", ("ORIGINAL_ID",)),
    # Committee transfers
    ("idx_transactions_committee_id", ("CONTRIBUTOR_PAYEE_COMMITTEE_ID",)),
    ("idx_transactions_committee_flag", ("is_committee_transaction",)),
]


def _quote_identifier(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def resolve_transaction_index_table(conn: sqlite3.Connection) -> str:
    """Return the writable transaction table behind CFOR's query views."""

    for table_name in ("transactions_all", "transactions"):
        found = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        if found is not None:
            return table_name
    raise RuntimeError(
        "Database has no indexable transaction table. Expected "
        "transactions_all (current schema) or transactions (legacy schema)."
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create CFOR's query indexes.")
    parser.add_argument(
        "--db",
        type=Path,
        default=Path("data/oregon_cf.db"),
        help="SQLite database path (default: data/oregon_cf.db)",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    db_path = args.db.expanduser().resolve()
    if not db_path.is_file():
        raise SystemExit(f"Database does not exist: {db_path}")

    start = time.time()
    print(f"Opening database:\n{db_path}\n")

    with sqlite3.connect(db_path) as conn:
        # Larger cache and temp in memory speeds index creation.
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA cache_size=-200000")

        try:
            transaction_table = resolve_transaction_index_table(conn)
        except RuntimeError as exc:
            raise SystemExit(str(exc)) from exc
        available_columns = {
            row[1]
            for row in conn.execute(
                f"PRAGMA table_info({_quote_identifier(transaction_table)})"
            )
        }
        print(f"Indexing base table: {transaction_table}\n")

        total = len(INDEXES)
        for i, (index_name, columns) in enumerate(INDEXES, start=1):
            missing = [column for column in columns if column not in available_columns]
            if missing:
                print(
                    f"[{i}/{total}] Skipping {index_name}: missing "
                    f"{', '.join(missing)}\n"
                )
                continue

            quoted_columns = ", ".join(_quote_identifier(column) for column in columns)
            sql = (
                f"CREATE INDEX IF NOT EXISTS {_quote_identifier(index_name)} "
                f"ON {_quote_identifier(transaction_table)} ({quoted_columns})"
            )
            print(f"[{i}/{total}] Creating index: {index_name}")
            t0 = time.time()
            conn.execute(sql)
            conn.commit()
            print(f"    Done in {time.time() - t0:.2f} sec\n")

        print("Running ANALYZE...")
        t0 = time.time()
        conn.execute("ANALYZE")
        conn.commit()
        print(f"ANALYZE completed in {time.time() - t0:.2f} sec\n")

    print(f"All done in {time.time() - start:.2f} sec")


if __name__ == "__main__":
    main()
