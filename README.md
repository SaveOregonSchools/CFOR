# CFOR

CFOR (Campaign Finance for Oregon, pronounced “see-fore”) is a local web application for searching, analyzing, and investigating Oregon campaign finance data. It provides focused queries for transactions, filers, contributors and payees, addresses, committee transfers, amended transactions, committee Statement of Organization history, Oregon penalty notices, explainable money-movement and reporting patterns, saved investigation cases, and optional natural-language database questions through a local Ollama model.

CFOR reads a read-only campaign database. Investigations live in separate
SQLite files. Choose unrestricted local access or protect the installation
with [UserMgr](https://github.com/SaveOregonSchools/UserMgr). Keep databases,
configuration and generated exports outside version control.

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

### Import Statements of Organization

Place the Oregon Secretary of State public-records CSV in `imports/Statements`
and run:

```powershell
.venv\Scripts\python scripts\import_statements_of_organization.py
```

The importer selects the newest CSV in that directory unless `--input` is
provided. It validates the delivered twelve-column schema, trims padding,
deduplicates exact repeated role rows, records source provenance and QA notes,
and replaces the rebuildable committee-statement history tables. By default it
also rebuilds investigation data so shared-person clues can use Statement of
Organization roles recorded during the dates being examined.

The source contains approved snapshots and effective/expiration timestamps. It
does not establish when the underlying officer, account, or election change
occurred, so CFOR retains the cited organization-deadline rule as deferred.

## Choose an access mode

CFOR requires an explicit mode and an absolute review file path. **Upgrading
a system with accounts or investigations?** Preserve the complete review
set and follow [the migration guide](docs/workspace-migration.md) before
starting the new release. Never initialize over existing work.

### Standalone for personal use

Every local visitor has full access to the local workspace. Use only on a
trusted single-user computer. For a **new** installation in PowerShell, run
the initialization command once. Use a private directory outside the checkout.

```powershell
$env:CFOR_ACCESS_MODE = "standalone"
$env:CFOR_REVIEWS_DB_PATH = Join-Path $env:LOCALAPPDATA "CFOR\local.db"
.venv\Scripts\python -m cfor.migrate init-standalone --reviews $env:CFOR_REVIEWS_DB_PATH
.venv\Scripts\cfor.exe
```

Open <http://127.0.0.1:5180>. For subsequent sessions set the same variables
or use the ignored `.env` file and run `cfor.exe`. The optional `CFOR_PORT`
changes the port. Standalone refuses protected workspace sets and cannot switch
to anyone’s personal cases.

### UserMgr for protected installations

Use `CFOR_ACCESS_MODE=usermgr`, the session-aware UserMgr client, a restricted
backend and a trusted HTTPS reverse proxy at `/cfor/`. A manager must approve
the application and grant roles. Each approved UUID needs a verified workspace
binding. The local development command refuses this mode. See
[access and registration](docs/accounts.md) and the
[Linux deployment and rollback guide](docs/linux-readiness.md).

## Research Console

Search the module directory with **/**, then press **Enter** to open the
first match. The category controls narrow the list. Grid and list choices
are saved in this browser. Every module also has a direct link.

**Statistics** counts the current database's record scopes and reports date
coverage and source counts. The default view excludes deleted, superseded and
non-complete transactions. One filer ID can have several recorded names.
Penalty searches return each case once, with transaction context across all
names for that ID.

**Preview rows** controls how many rows appear in the browser, up to 10,000.
**Export CSV** uses the module's full result, including its filters and maximum
row setting. A smaller preview does not reduce that export. Ask Database
exports the exact Research answer, or revalidates and runs the displayed SQL
in either advanced mode.

See [Performance measurements and limits](docs/console-performance.md) for
the local comparison and verification details.

### Find a committee from a report

Use **Find by name** beside a committee or filer ID field. Enter part of a
name, a prior name, or an ID. Compare the ID, type and dates for similarly
named committees. Choose a result to fill the field. Multi-ID fields let you
add more committees and remove them individually. Manual ID entry still works.
In name-only searches, **Find** inserts text and the module's usual name
matching rules apply.

The shared lookup uses the snapshot's filer directory and approved statements.
IDs found only on the other side of a reported committee transfer are labeled
separately. The latest recorded type can differ from the type on a transaction
date. Finding a committee does not guarantee receipts in the selected period.

### Outside Money

Open **Filers and committees → Outside Money**. **Simple** automatically ranks
PACs from January 1 through the latest transaction date in the snapshot year.
Choose **Outside dollars** for direct cash receipts from reported addresses
outside Oregon, or **Outside share** to divide this amount by all cash receipts
including unknown locations. Open **Find a committee or change dates** on a
phone to adjust the period or compare specific committees.

**Transfer leads** ranks the full value of Oregon-address committee transfers
whose senders had already received at least $10,000 and 25% of their cash from
outside Oregon. These adjustable screening thresholds apply from the start date
through the day before each transfer. Only explicit sender IDs qualify. The
list includes recipients with no direct outside receipts. Transfers stay
separate from direct outside dollars because the filings cannot establish the
original source of a transfer. Select a transfer amount, then the sender's
earlier outside receipts, to inspect the filings. **Back to ranking** restores
the list. The CSV includes all matching ranks and the thresholds.

**Advanced** retains the full reports, maps and election filters. Switching
to Simple keeps dates, recipient IDs and committee type and clears the other
advanced filters. Choose **Advanced**, then **Try Measure 118 committees**, rank by share and open
**Money trails** for Oregon Rebate PAC. Choose **Inspect funding** for
the sender’s contributors or **View earlier receipts** to end the search
on the day before the transfer.

- **Recipients** ranks filer IDs by selected dollars, share or count. Enter
  verified committee IDs to compare ballot campaigns. The example uses two
  committees linked to Measure 118 in
  [campaign reporting](https://oregoncapitalchronicle.com/2024/09/25/oregon-rebate-measure-118-could-cost-state-at-least-1-billion-annually-legislators-hear/).
  [Filer 23799’s statement](https://secure.sos.state.or.us/orestar/sooDetail.do?sooRsn=100896)
  records opposition. The extract lacks comprehensive measure positions
  and allocations. A committee’s full receipts cannot establish spending
  on one campaign.
- **Sources**, **States & countries** and **Cities** group contributions by
  reported information. Select a dollar amount to inspect receipts or a
  recipient count to compare those committees. Source groups use exact names,
  types, locations and committee IDs. Names can be shared or vary across
  reports. The multiple-recipient option filters the source ranking only.
- **Timeline** compares months with receipts. The map and monthly chart
  cover all sources for the selected recipients. Select a tile or bar to
  inspect its receipts. An address alone cannot establish residence,
  citizenship, ultimate funding or intent.
- **Receipts** includes transaction and original IDs, filing links and a
  case-saving option in the active investigation workspace. CSV includes
  the entire matching report, dates and filters. Receipt and trail exports
  include source filenames and line numbers when available.
- **Money trails** follows cash contributions from Oregon addresses with
  explicit sending committee IDs. The sender’s full-period mix can include
  later receipts. Earlier funding filters count contributions from the start
  date through the day before the transfer. Missing history remains unknown.
  Each trail attaches the recipient’s report once. Never add upstream dollars
  to the transfer amount or infer which funds financed it.

The module reads the existing campaign snapshot. Cash and in-kind reports
use separate positive, current, complete and nondeleted contributions.
Shares use all receipts of the chosen type in the recipient and date scope,
including miscellaneous and unknown locations. Contributor filters change
the numerator. Outside Oregon includes other states, DC, territories and
international addresses. Missing or conflicting geography stays unknown.
Rankings omit recipients with no selected receipts unless requested by ID.
Minimums apply before the preview limit and leave the overview intact.
Refunds, loans, vendor payments and sender-side expenditures are excluded.
Gross totals across committees can include the same money more than once.

Election, office and committee-type filters use approved Statements of
Organization in effect at the end of each transaction date. Missing history
limits coverage. Open statements remain effective unless an expiration is
recorded. No additional download or database rebuild is required.

## In-app module help

Every query page has a **Help** button beside its title. The modal guide explains
how that module works, the questions it is useful for, at least two example
searches, and important interpretation limits. Help content is maintained in
`src/cfor/module_help.py`, separately from query execution code, and is covered
by a completeness test so a current module cannot silently lose its guide.

## Ask Database and optional local Ollama search

**Research** is the default. Try “Top 10 committees by cash contributions
received in 2025” and then “Which of those had penalties?” with **Continue
this search** selected. The follow-up uses the actual ranked filer IDs.
Uncheck the box to start over. Example buttons always start fresh.
Check the selected dates, subject, sources and filters in the results.
The [research and investigation guide](docs/research-and-investigations.md)
explains the available questions, matching rules and benchmark results.

Add the Ollama settings to your ignored `.env` file. If you have no `.env`
yet, use `.env.example` as a starting point. Preserve your access mode and storage paths.

```text
OLLAMA_ENDPOINTS=http://localhost:11434/api/chat
OLLAMA_MODEL=qwen3.5:9b
OLLAMA_TIMEOUT=180
```

Separate fallback endpoints with commas. Research answers recognized questions
locally and may send unfamiliar questions to Ollama for topic selection.
**Generate SQL** sends the schema guide, scope and question. One model repair
may include SQL and the error message. Ask results stay local. **Manual SQL**
uses the sources named in your SQL without contacting Ollama. Both advanced
modes validate a single read-only SELECT or WITH query, approved sources and
columns, and a final numeric LIMIT from 1 to 500. Choose **Validate SQL without
running it** to compile a draft. SQL execution has a 30-second cutoff within
a 90-second search budget.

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

Pattern-result rows include a save/review control. Each lead records a stable
finding ID, investigation name, review label, notes, interest score, committee
and transaction IDs, dates and an explanation. In protected mode Users have
personal cases. Admins can switch between their own cases and the shared
workspace on **Investigations**. Linux sites can enable
[automatic workspace setup on first visit](docs/workspace-migration.md#automatic-setup-on-first-visit).
[Back up the shared file, personal files, ownership map and any provisioning
history together](docs/workspace-migration.md#future-provisioning-and-backups).

Open the **Investigation Dashboard** from the home page to:

- create and organize cases with a scope note and open, paused, or closed status;
- edit finding labels and notes or exclude an exact reviewed result from future detector output;
- inspect an attached transaction and penalty timeline and committee-money network;
- review detector feedback and false-positive rates by pattern type;
- export a case evidence CSV or printable evidence report; and
- optionally generate a structured evidence brief with the configured local Ollama model.

The evidence-brief prompt requires the model to separate observations from inferences, list benign explanations, recommend follow-up checks, and avoid legal conclusions. It sends the detector payload, review label, selected fields from attached transactions and any matching penalty case to the configured endpoint. Only enable it with a trusted endpoint.

## Build a database

Obtain a transaction export from the Oregon Secretary of State. The builder
accepts one file, several files, a glob, or a directory containing CSV/TXT
parts. Validate first and build to a new sibling database before replacing the
database used by the app:

```powershell
.venv\Scripts\python scripts\build_database.py `
  --input "C:\path\to\Transactions" `
  --db "data\oregon_cf_new.db" `
  --scan-only

.venv\Scripts\python scripts\build_database.py `
  --input "C:\path\to\Transactions" `
  --db "data\oregon_cf_new.db" `
  --supplemental-from "data\oregon_cf.db"
```

The builder auto-detects the legacy public export and the 84-column full
database extract, preserves every raw field and source-file hash, audits date
corrections, retains deleted and non-complete records, and promotes the staged
database only after row-count and integrity checks pass. Normal query tools use
the current Complete, non-deleted version of each transaction chain by default;
selected explorer modules offer a record-scope selector for current
non-complete records or the full source history (including deletions). The
Changed / Amended Transaction Chains module defaults to full history so its
results include every supplied version; its selector can narrow the displayed
rows without changing how a changed chain is identified. Run
`python scripts\optimize_indexes.py --db data\oregon_cf.db` if indexes need to
be refreshed separately.

## Development

```powershell
.venv\Scripts\python -m pytest
```

The query modules live in `src/cfor/queries`. Each supplies metadata, form rendering,
`run(form)` and `export_rows(form)`. Optional `preview(form, limit)` lets a module
bound the database read. The web app requests one extra row to detect truncation.
Keep debug off and restart the app after changing modules or templates. Run
tests against temporary databases. Never update an open immutable database in place.

### Investigation Patterns

**Committee Transaction Reconciliation** compares cash expenditures and cash
contributions using directed committee IDs and equal amounts to the cent.
Choose an inclusive date range, an optional committee ID on either side, and
a date window (default seven days; zero requires the same date). Results show
all report IDs, dates and amounts for unique reciprocal pairs. A second pass
compares two reports against one equal total in either direction. Different
dates and combined amounts remain tentative. Competing assignments stay open.
Counterparts and competing reports outside the selected range are considered
within the matching window. Matching precedes result limits and status filters.

This module reads the derived committee ledger; rebuild investigation data after
transaction imports. Missing committee IDs, undated/nonpositive amounts, and
non-cash transaction types are outside its scope. Both IDs must appear in filer
data, which does not independently verify historical PAC registration. A report
not found is a data/search observation, not a conclusion about filing compliance.

The Investigation Patterns module detects return flows, two-step committee
paths, recurring paths on independent dates, and three-committee cycles.
The cash pattern modules use grouped reports. Each result shows its
review queue, ranking reasons, evidence quality and next check. Expand a lead
to inspect source records and save it, or choose **Show all result columns**.

**Rapid Transfer Review** compares the middle committee’s own reported dates
and local spending shares. Choose **Only parallel routes** to look for the
same source and destination through different committees. **Employer
Contribution Clusters** compares same-day gifts with wider giving activity.
**Payee and Committee Role Matches** checks reported names against dated
statements and distinguishes reimbursements. See the [investigative methods
and blinded review](docs/investigative-methods.md) for sources, examples,
testing and interpretation limits.

The Committee Activity Patterns module adds
rapid outbound hub/spoke dispersal, repeated-amount bursts to multiple
committees, and year-over-year transfer activity shifts. Cross-Committee
Coordination Patterns adds synchronized equal-amount transfers, converging
funding bursts, and rapid pass-through/dispersal observations. These modules
rank patterns using transparent features such as timing, amount similarity,
counterparties, corroborating reports, and shared transaction-attestation or
Statement of Organization names.

Reporting & Compliance Review applies the versioned observational ruleset in
`src/cfor/rules/reporting_observations_v2.json` to original filing dates,
bulk clusters, material changes from the original, revisions to the committee
ID or purpose code since the linked prior filing, and selected penalty cases.
These are observations for follow-up. The rules do not decide legal compliance.

### Oregon Law Review

Oregon Law Review is a separate, citation-backed research module. Ruleset
`2026.08-v1` was verified on August 5, 2026 against [ORS Chapter
260](https://www.oregonlegislature.gov/bills_laws/ors/ors260.html), the Oregon
Secretary of State's [Campaign Finance Manual, revision
01/2025](https://sos.oregon.gov/elections/Documents/campaign-finance.pdf), and
the [ORESTAR Transaction Filing
manual](https://sos.oregon.gov/elections/documents/orestartransfiling.pdf).
This first ruleset is intentionally limited to transactions dated January 1,
2025 through January 28, 2026. That is the ruleset's supported period,
even when the underlying transaction database extends beyond it.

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
needed underlying change dates, election classifications/calendars, deposit
dates, or reliable transaction classifications are available and the applicable
law version has been verified.

Results are research leads for human review; they do not establish common
control, improper conduct, or a violation of law. Historical penalty totals are
shown only as context and do not increase a pattern's interest score.

## Data and attribution

The initial working transaction database was derived from Oregon Secretary of State campaign finance data obtained through a public records request dated January 28, 2026. The optional Statement of Organization history is derived from an Oregon Secretary of State public-records extract, and the optional penalty table comes from Oregon's public Campaign Finance Penalty Notices dataset. Users are responsible for obtaining, validating, and updating their own source data. CFOR is not affiliated with or endorsed by the Oregon Secretary of State.

## License

Copyright © 2026 Save Oregon Schools, LLC.

CFOR is free software licensed under the [GNU Affero General Public License v3.0](LICENSE). If you run a modified version as a network service, the AGPL requires you to offer its corresponding source code to users of that service.

The Save Oregon Schools name and logo are subject to the separate [trademark and branding notice](TRADEMARKS.md).
