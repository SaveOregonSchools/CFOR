# Hosting CFOR on Brad

**Ready for private staging.** The existing database can move intact. CFOR
already exposes a Flask application, supports explicit data paths and uses
[SQLite's portable file format](https://www.sqlite.org/onefile.html). The
remaining work is to check Brad, configure a private service, verify a
restored copy and test the proxy. Public or multi-user access would
need additional safeguards for investigations.

This assessment used the Windows workspace and the local Brad Server Toolbox
configuration on December 18, 2026. Brad was never contacted or changed. Its
installed versions, active routes, free disk and memory, port availability,
backups and Ollama availability remain unverified.

The Windows build produced a Python wheel with all 20 modules, templates,
static assets, rules and AI schema. It passed route, query and CSV checks
from an isolated extraction. The local browser test also mounted the app
under `/cfor/` and checked navigation, forms, exports and case creation.
That verifies application paths. Gunicorn and the actual Nginx configuration
still need a staging test on Linux.

## Data to keep

| Local files | Bytes | Purpose |
| --- | ---: | --- |
| `data/oregon_cf.db` | 8,469,123,072 | Read-only campaign data, source manifest, derived ledger, statements and penalties |
| `data/cfor_reviews.db` | 36,864 | Writable cases, reviews, notes, exclusions and generated briefs |
| `imports/Transactions/` | 2,056,876,775 | Four original transaction CSVs |
| `imports/Statements/` and `data/incoming/` | 18,625,055 | Statement and penalty CSVs |
| `data/oregon_cf_20260826.qa_report.json` and `data/oregon_cf_20260826_qa/` | 31,265 | Build checks, date corrections and import logs |

The two databases total **7.89 GiB**. Keeping the source and audit files
brings the total to **9.82 GiB**. Budget roughly **25–30 GiB** of free local
space for the initial set, a second database and working room. Measure peak
space separately for future rebuilds and budget independent backups.

Read-only inspection confirmed these baseline values for the default paths.
Recheck any path overrides and counts at cutover.

| Check | Expected value for this copy |
| --- | ---: |
| `transactions` (current Complete, non-deleted) | 3,069,697 |
| Default transaction date range | 2001-03-27 to 2026-08-24 |
| `transactions_non_deleted` | 3,083,805 |
| `transactions_all` | 3,192,107 |
| `filers` (name and ID combinations) / distinct filer IDs | 8,329 / 7,541 |
| `committee_money_edges` (individual reports) | 241,827 |
| `committee_statements` / `committee_statement_people` | 19,856 / 112,288 |
| `campaign_finance_penalties` | 818 |

All four transaction CSVs matched the sizes and SHA-256 hashes in
`source_file_manifest`. The supplemental filenames matched
`cfor_data_imports`. The Windows paths in the manifest record provenance.
Queries read SQLite directly, so leave those paths intact. Keep the source
files separately for rebuilds. The August QA report records a successful
`quick_check` at activation. Verify the new snapshots independently.

## Proposed private service

- **Release.** Use a reviewed revision containing the statement, reconciliation
  and record-scope work, all query modules, templates, static assets, rule
  files and AI schema. The refresh branch includes the work that was
  uncommitted at the beginning of this assessment.
  Build a fresh Linux virtual environment with Python 3.10+ and install CFOR
  and Gunicorn. The Ubuntu CI workflow targets Python 3.10 and 3.14. Run
  the tests with isolated paths on the target Python and SQLite versions.
  Confirm the current build's Flask, SQLite and query performance before
  replacing an existing service or adding a dashboard link.
- **Storage.** Set `OR_CF_DB_PATH=/srv/cfor/data/oregon_cf.db` and
  `CFOR_REVIEWS_DB_PATH=/var/lib/cfor/cfor_reviews.db` in the systemd service
  environment before import. The service account needs read access to the
  first database and write access to the second and its directory. Keep both
  outside the web root. The review store can create a new database on a
  missing path, so verify the expected file before first startup.
- **Routing.** Serve `cfor.web:app` under systemd on loopback, provisionally
  `127.0.0.1:5180`, with debug off. Mirror the IRS990 route in the toolbox's
  `nginx/toolbox.conf`. Redirect `/cfor` to `/cfor/`, preserve the full request
  path upstream and have Nginx set `SCRIPT_NAME` to `/cfor`. Trust only the
  local proxy for [Gunicorn's forwarding headers](https://gunicorn.org/reference/settings/).
  Add a toolbox link after verification. The existing `deploy/update-apps.sh`
  updates IRS990 and OSINT and has no CFOR deployment step.
- **Access.** CFOR shares a single review store and has no built-in login,
  per-user permissions or CSRF tokens. Restrict initial access to the
  investigator. Before broader access, add authenticated HTTPS, decide who
  can read and edit cases and protect writes against
  [cross-site requests](https://flask.palletsprojects.com/en/stable/web-security/).
- **Optional AI.** Normal searches and manual SQL can run without Ollama.
  Configure `OLLAMA_ENDPOINTS`, `OLLAMA_MODEL` and `OLLAMA_TIMEOUT` separately
  for a trusted endpoint. On Brad, localhost means Brad. Evidence briefs send
  detector details, selected transaction fields and any matched penalty
  record. Test fallback endpoints and timeouts before enabling this feature.

## Rehearsal, cutover and rollback

1. Check server capacity, runtime, port and existing routes. Save the current
   dashboard and proxy configuration. Pause Windows imports and review edits.
   Make fresh [SQLite backup snapshots](https://www.sqlite.org/backup.html)
   of both databases. Both used DELETE journaling at inspection, but import
   and indexing scripts can enable [WAL](https://www.sqlite.org/wal.html).
   Never separate a live database from its journal.
2. Transfer snapshots privately and compare their SHA-256 hashes before
   starting the service. Run `PRAGMA quick_check` on both restored files.
   Compare the table above and the actual review and case counts at freeze.
   Keep Windows intact. Test writes against a disposable review copy.
3. Test through `/cfor/` with real query results. Verify assets, each record
   scope, a transaction lookup, reconciliation, a full CSV, saving and
   reopening a finding, report printing and evidence export. Restart and
   verify persistence. Measure memory and latency with concurrent queries
   and a large export. Validate Nginx and the other toolbox routes.
4. Refresh the snapshots if Windows changed during rehearsal. Activate only
   the verified files and keep a single writable review store. Back it up
   after cutover and test a restore. For future imports or index changes,
   work on a separate copy using explicit Linux `--db` and `--input` paths
   where applicable. Stop readers before switching copies and restart the
   service. CFOR uses [SQLite immutable mode](https://www.sqlite.org/uri.html)
   which skips file locking and change detection.
5. To roll back, stop CFOR on Brad, preserve any new reviews and restore the
   prior proxy and dashboard configuration. If Linux accepted edits, verify
   and restore its latest review snapshot to a separate Windows path before
   resuming there. Keep the original copies until recovery is verified.
