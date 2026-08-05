import argparse
import sqlite3
import time
from pathlib import Path

INDEXES = [

    # Contributor/payee search
    """
    CREATE INDEX IF NOT EXISTS idx_transactions_contrib_norm
    ON transactions(contributor_payee_norm)
    """,

    """
    CREATE INDEX IF NOT EXISTS idx_transactions_contrib_name_norm
    ON transactions(contributor_payee_name_norm)
    """,

    """
    CREATE INDEX IF NOT EXISTS idx_transactions_contrib_filer_date
    ON transactions(
        contributor_payee_name_norm,
        FILER_ID,
        tran_date_iso
    )
    """,

    """
    CREATE INDEX IF NOT EXISTS idx_transactions_contrib_state_zip
    ON transactions(
        contributor_payee_name_norm,
        state_norm,
        zip5
    )
    """,

    # Address search
    """
    CREATE INDEX IF NOT EXISTS idx_transactions_address_house
    ON transactions(addr_house_number)
    """,

    """
    CREATE INDEX IF NOT EXISTS idx_transactions_address_street
    ON transactions(addr_street_name)
    """,

    """
    CREATE INDEX IF NOT EXISTS idx_transactions_address_zip
    ON transactions(zip5)
    """,

    """
    CREATE INDEX IF NOT EXISTS idx_transactions_address_city_state
    ON transactions(city_norm, state_norm)
    """,

    # Date + amount
    """
    CREATE INDEX IF NOT EXISTS idx_transactions_date
    ON transactions(tran_date_iso)
    """,

    """
    CREATE INDEX IF NOT EXISTS idx_transactions_amount
    ON transactions(amount_num)
    """,

    # Changed/amended transactions
    """
    CREATE INDEX IF NOT EXISTS idx_transactions_original_id
    ON transactions(ORIGINAL_ID)
    """,

    # Committee transfers
    """
    CREATE INDEX IF NOT EXISTS idx_transactions_committee_id
    ON transactions(CONTRIBUTOR_PAYEE_COMMITTEE_ID)
    """,

    """
    CREATE INDEX IF NOT EXISTS idx_transactions_committee_flag
    ON transactions(is_committee_transaction)
    """,
]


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

    start = time.time()

    print(f"Opening database:\n{db_path}\n")

    conn = sqlite3.connect(db_path)

    # Larger cache and temp in memory speeds index creation.
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("PRAGMA cache_size=-200000")

    cur = conn.cursor()

    total = len(INDEXES)

    for i, sql in enumerate(INDEXES, start=1):

        idx_name = (
            sql.strip()
            .split("\n")[1]
            .strip()
        )

        print(f"[{i}/{total}] Creating index: {idx_name}")

        t0 = time.time()

        cur.execute(sql)
        conn.commit()

        elapsed = round(time.time() - t0, 2)

        print(f"    Done in {elapsed} sec\n")

    print("Running ANALYZE...")

    t0 = time.time()

    cur.execute("ANALYZE")
    conn.commit()

    elapsed = round(time.time() - t0, 2)

    print(f"ANALYZE completed in {elapsed} sec\n")

    conn.close()

    total_elapsed = round(time.time() - start, 2)

    print(f"All done in {total_elapsed} sec")


if __name__ == "__main__":
    main()
