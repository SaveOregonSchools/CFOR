# CFOR

CFOR (Campaign Finance for Oregon, pronounced “see-fore”) is a local web application for searching, analyzing, and investigating Oregon campaign finance data. It provides focused queries for transactions, filers, contributors and payees, addresses, committee transfers, amended transactions, Oregon penalty notices, explainable money-movement and reporting patterns, saved investigation cases, and optional natural-language database questions through a local Ollama model.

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
$env:OR_CF_DB_PATH = "C:\CampaignData\oregon_cf.db"
```

The environment variable takes precedence over the default project-local path.

For an existing CFOR database, build the derived committee-money ledger used by
the investigation modules:

```powershell
.venv\Scripts\python scripts\build_investigation_data.py --db data\oregon_cf.db
```

This is an additive, repeatable upgrade: source transaction rows are not changed.
New databases created by `scripts/build_database.py` include this step automatically.

### Import Oregon penalty notices

Download the CSV export from Oregon's [Campaign Finance Penalty Notices dataset](https://data.oregon.gov/Administrative/Campaign-Finance-Penalty-Notices/fku5-vh2b) and place it in `data/incoming` with a name such as `Campaign_Finance_Penalty_Notices_20260805.csv`. Import the newest matching file with:

```powershell
.venv\Scripts\python scripts\import_penalty_notices.py
```

Pass `--input` to select a different file. The importer validates the nine-column Oregon schema, rejects duplicate case numbers, and replaces the rebuildable `campaign_finance_penalties` table. The source CSV and generated database remain excluded from Git.

Penalty notices are enforcement context, not CFOR findings. Oregon's dataset begins with January 2023 cases and is updated monthly after final orders. Always read the case status: cases may be paid, waived, under the assessment threshold, closed with no violation, assessed, or referred to collections.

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

## In-app module help

Every query page has a **Help** button beside its title. The modal guide explains
how that module works, the questions it is useful for, at least two example
searches, and important interpretation limits. Help content is maintained in
`src/cfor/module_help.py`, separately from query execution code, and is covered
by a completeness test so a current module cannot silently lose its guide.

## Optional local Ollama search

Copy `.env.example` to the ignored `.env` file and configure your local Ollama `/api/chat` endpoint(s) and model:

```text
OLLAMA_ENDPOINTS=http://localhost:11434/api/chat
OLLAMA_MODEL=qwen3.5:9b
OLLAMA_TIMEOUT=180
```

Separate fallback endpoints with commas. The **Ask the Campaign Finance Database** module sends only its schema guide and your question to those endpoints; database rows and results remain local. Generated SQL is shown in the results and must pass CFOR's conservative validator: one `SELECT`/`WITH` statement, approved tables and qualified columns, a numeric limit of 500 or fewer, no write/admin keywords, read-only SQLite access, and a 30-second execution cutoff. You can also paste SQL into manual validation mode without contacting Ollama.

The model schema is maintained in `src/cfor/ai/cfor_ai_schema.md` and is included
fresh in every generation and model-repair request. CFOR additionally performs
deterministic local repairs for a small set of unambiguous model mistakes, such
as aggregate functions placed in `GROUP BY` and committee-style column names
mistakenly used for the `filers` table.

After a successful run, generated SQL and its validation status are displayed
once above a data-only results table and are omitted from CSV exports. When each
result row directly identifies a filer or committee, CFOR requires `filer_id`
alongside the name; global aggregates that do not represent individual filers
are not forced into filer-level grouping.

## Investigation workflow

Pattern-result rows include a local save/review control. A saved lead records a stable finding ID, investigation name, human review label, notes, interest score, committee IDs, transaction IDs, dates, and explanation in `data/cfor_reviews.db`. This sidecar database is ignored by Git and can be relocated with `CFOR_REVIEWS_DB_PATH`.

Open the **Investigation Dashboard** from the home page to:

- create and organize cases with a scope note and open, paused, or closed status;
- edit finding labels and notes or exclude an exact reviewed result from future detector output;
- inspect an attached transaction and penalty timeline and committee-money network;
- review detector feedback and false-positive rates by pattern type;
- export a case evidence CSV or printable evidence report; and
- optionally generate a structured evidence brief with the configured local Ollama model.

The evidence-brief prompt requires the model to separate observations from inferences, list benign explanations, recommend follow-up checks, and avoid legal conclusions. It sends only the saved detector record to the configured local endpoint; it does not send database rows, addresses, or employer fields.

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

The Investigation Patterns module detects return flows, two-step committee
paths, and three-committee cycles. The Committee Activity Patterns module adds
rapid outbound hub/spoke dispersal, repeated-amount bursts to multiple
committees, and year-over-year transfer activity shifts. Cross-Committee
Coordination Patterns adds synchronized equal-amount transfers, converging
funding bursts, and rapid pass-through/dispersal observations. These modules
rank patterns using transparent features such as timing, amount similarity,
counterparties, corroborating reports, and shared transaction-filing names.

Reporting & Compliance Review applies the versioned observational ruleset in
`src/cfor/rules/reporting_observations_v1.json` to recorded filing delays,
late-filing clusters, rare transaction-version changes, and selected penalty
statuses. The ruleset is deliberately versioned and descriptive: it does not
encode or claim Oregon legal deadlines, excuses, liability, or violations.

### Oregon Law Review

Oregon Law Review is a separate, citation-backed research module. Ruleset
`2026.08-v1` was verified on August 5, 2026 against [ORS Chapter
260](https://www.oregonlegislature.gov/bills_laws/ors/ors260.html), the Oregon
Secretary of State's [Campaign Finance Manual, revision
01/2025](https://sos.oregon.gov/elections/Documents/campaign-finance.pdf), and
the [ORESTAR Transaction Filing
manual](https://sos.oregon.gov/elections/documents/orestartransfiling.pdf).
This first ruleset is intentionally limited to transactions dated January 1,
2025 through the current database cutoff, January 28, 2026.

The current public export supports six narrowly scoped checks:

- a recorded filing date later than the recorded ORESTAR due date;
- contributor identity, address, occupation, and employer fields after the
  reported calendar-year aggregate exceeds $100;
- payee, location, and purpose fields after that aggregate exceeds $100;
- blank descriptions where an ORESTAR purpose or subtype calls for one;
- missing lender, interest-rate, or repayment-schedule fields for received
  loans; and
- a targeted, conservative cross-report check for committee-sourced in-kind
  contributions.

Every result carries its rule version, source citation, evidence summary,
fields to review, and known limitations. The result vocabulary is explicit:
`potential_issue`, `additional_facts_needed`, `cannot_evaluate`,
`appears_consistent`, or `not_applicable`. These are triage states, not legal
conclusions. In particular, occupation or employer gaps can require private
written-request records, amendments can obscure an original filing time, and
an unmatched in-kind report is classified as `cannot_evaluate`.

Seven candidate rules remain visible but disabled with their data dependency:
election-window deadlines, Statement of Organization deadlines, limited-
expenditure certificates, legislative-session reporting, independent-
expenditure reporting, campaign-account deposit timing, and contribution-limit
rules that become operative in 2027. CFOR will not activate them until the
needed committee histories, election classifications/calendars, deposit dates,
or reliable transaction classifications are available and the applicable law
version has been verified.

Results are research leads for human review; they do not establish common
control, improper conduct, or a violation of law. Historical penalty totals are
shown only as context and do not increase a pattern's interest score.

## Data and attribution

The initial working transaction database was derived from Oregon Secretary of State campaign finance data obtained through a public records request dated January 28, 2026. The optional penalty table comes from Oregon's public Campaign Finance Penalty Notices dataset. Users are responsible for obtaining, validating, and updating their own source data. CFOR is not affiliated with or endorsed by the Oregon Secretary of State.

## License

Copyright © 2026 Save Oregon Schools, LLC.

CFOR is free software licensed under the [GNU Affero General Public License v3.0](LICENSE). If you run a modified version as a network service, the AGPL requires you to offer its corresponding source code to users of that service.

The Save Oregon Schools name and logo are subject to the separate [trademark and branding notice](TRADEMARKS.md).
