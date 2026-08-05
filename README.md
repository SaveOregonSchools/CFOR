# CFOR

CFOR (Campaign Finance for Oregon, pronounced “see-fore”) is a local web application for searching and analyzing Oregon campaign finance transactions. It provides focused queries for transactions, filers, contributors and payees, addresses, committee transfers, amended transactions, money-flow summaries, and explainable investigation patterns.

The application reads a local SQLite database in read-only mode. Campaign finance data and generated exports are intentionally not stored in this repository.

## Requirements

- Python 3.10 or newer
- An Oregon campaign finance SQLite database built with `scripts/build_database.py`

## Install

From PowerShell:

```powershell
git clone https://github.com/SaveOregonSchools/CFOR.git
cd CFOR
py -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
```

## Configure the database

Place a database at `data/oregon_cf.db`, or point CFOR at an existing database:

```powershell
$env:OR_CF_DB_PATH = "C:\Projects\CFDB\DB\oregon_cf.db"
```

The environment variable takes precedence over the default project-local path.

For an existing CFOR database, build the derived committee-money ledger used by
the Investigation Patterns module:

```powershell
.venv\Scripts\python scripts\build_investigation_data.py --db data\oregon_cf.db
```

This is an additive, repeatable upgrade: source transaction rows are not changed.
New databases created by `scripts/build_database.py` include this step automatically.

## Run

```powershell
.venv\Scripts\cfor.exe
```

Open <http://127.0.0.1:5180>. Port 5180 is CFOR's default and can be changed with `CFOR_PORT`:

```powershell
$env:CFOR_PORT = "5181"
.venv\Scripts\cfor.exe
```

CFOR binds only to `127.0.0.1` by default. Set `CFOR_HOST` deliberately if the application needs to be reachable from another computer.

## Build a database

Obtain a transaction export from the Oregon Secretary of State, then run:

```powershell
.venv\Scripts\python scripts\build_database.py `
  --input "C:\path\to\transactions.txt" `
  --db "data\oregon_cf.db" `
  --replace `
  --encoding latin-1
```

Use `--scan-only` first to validate a new source file. The builder also produces a QA report and logs malformed rows. Run `python scripts\optimize_indexes.py --db data\oregon_cf.db` if indexes need to be refreshed separately.

## Development

```powershell
.venv\Scripts\python -m pytest
```

The query modules live in `src/cfor/queries`. Each module supplies metadata, form rendering, preview execution, and streaming export behavior to the web application.

### Investigation Patterns

The Investigation Patterns module currently detects return flows, two-step
committee paths, and three-committee cycles. It ranks patterns using transparent
features such as timing, amount similarity, corroborating reports, and shared
transaction-filing names. Results are research leads for human review; they do
not establish common control, improper conduct, or a violation of law.

## Data and attribution

The initial working database was derived from Oregon Secretary of State campaign finance data obtained through a public records request dated January 28, 2026. Users are responsible for obtaining, validating, and updating their own source data. CFOR is not affiliated with or endorsed by the Oregon Secretary of State.

## License

Copyright © 2026 Save Oregon Schools, LLC.

CFOR is free software licensed under the [GNU Affero General Public License v3.0](LICENSE). If you run a modified version as a network service, the AGPL requires you to offer its corresponding source code to users of that service.

The Save Oregon Schools name and logo are subject to the separate [trademark and branding notice](TRADEMARKS.md).
