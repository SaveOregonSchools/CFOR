# Hosting CFOR on Brad

**Ready for private staging.** The existing database can move intact. CFOR
already exposes a Flask application, supports explicit data paths and uses
[SQLite's portable file format](https://www.sqlite.org/onefile.html). The
remaining work is to check Brad, configure a private service, verify a
restored copy and test the proxy. CFOR now requires sign-in. Rehearse
both roles and the recovery of personal investigations before inviting users.

This assessment used the Windows workspace and the local Brad Server Toolbox
configuration on December 18, 2026. Brad was never contacted or changed. Its
installed versions, active routes, free disk and memory, port availability,
backups and Ollama availability remain unverified.

The original Windows assessment preceded account support. That build
produced a Python wheel with all 20 modules, templates,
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

The two original databases total **7.89 GiB**. Keeping the source and audit files
brings the total to **9.82 GiB**. Budget roughly **25–30 GiB** of free local
space for the initial set, a second database and working room. Measure peak
space separately for future rebuilds and budget independent backups.
These estimates exclude `accounts.sqlite3` and `data/cfor_reviews.db.users/`.
Measure both at transfer time. The account database maps users to their
personal review files. Preserve them as a set with the shared review database.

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

- **Release.** Use a reviewed revision containing account controls, all
  query modules, templates, static assets, rule files and AI schema.
  Build a fresh Linux virtual environment with Python 3.10+ and install CFOR
  and Gunicorn. The Ubuntu CI workflow targets Python 3.10 and 3.14. Run
  the tests with isolated paths on the target Python and SQLite versions.
  Confirm the current build's Flask, SQLite and query performance before
  replacing an existing service or adding a dashboard link.
- **Storage.** Set `OR_CF_DB_PATH=/srv/cfor/data/oregon_cf.db` and
  `CFOR_REVIEWS_DB_PATH=/var/lib/cfor/cfor_reviews.db` in the systemd service
  environment before import. The service account needs read access to the
  first database and write access to the second, its parent and the directory
  `/var/lib/cfor/cfor_reviews.db.users/`. Keep these outside the web root.
  The review store can create a new database on a missing path, so verify
  the expected file before first startup.
- **Accounts.** Follow [Accounts and investigations](accounts.md). For an
  independent installation use `CFOR_AUTH_DIR=/var/lib/cfor-access`. Keep
  this directory separate from both data paths and private to the service
  user (directory `0700`, file `0600`). Restore an existing account snapshot
  with its reviews. On a fresh installation run
  `python -m cfor.access init YOUR_LOGIN` under that user. To share an
  existing IRS990 directory on Brad, point CFOR to it explicitly and use
  `python -m cfor.access grant YOUR_LOGIN Admin`
  for a permanent identity. Switching directories does not merge existing
  accounts or transfer personal cases. Never overwrite Brad's account store
  with an unrelated Windows backup.
- **Runtime.** Serve `cfor.web:app` with Gunicorn under systemd on loopback,
  provisionally `127.0.0.1:5180`. Keep debug off. Use a single worker with
  threads because Ask Database keeps follow-up state in process memory.
  Set `CFOR_AUTH_SECURE=1`. To keep sessions across restarts, give CFOR
  its own private random `CFOR_SECRET_KEY` of at least 32 characters.
- **Routing.** Use a dedicated HTTPS hostname. Keep Nginx in front of the
  loopback service, reject unknown hosts, replace client scheme headers and
  forward `X-Forwarded-Proto: https` on the TLS listener. Trust only the
  local proxy for [Gunicorn's forwarding headers](https://gunicorn.org/reference/settings/).
  A path prefix alone cannot isolate cookies between apps. If the service
  uses `/cfor/`, test the full mount and trusted `SCRIPT_NAME` independently.
  Add a toolbox link after verification. The existing `deploy/update-apps.sh`
  updates IRS990 and OSINT and has no CFOR deployment step.
- **Optional AI.** Normal searches and manual SQL can run without Ollama.
  Configure `OLLAMA_ENDPOINTS`, `OLLAMA_MODEL` and `OLLAMA_TIMEOUT` separately
  for a trusted endpoint. On Brad, localhost means Brad. Evidence briefs send
  detector details, selected transaction fields and any matched penalty
  record. Test fallback endpoints and timeouts before enabling this feature.

## Rehearsal, cutover and rollback

1. Check server capacity, runtime, port and existing routes. Save the current
   dashboard and proxy configuration. Pause Windows imports, review edits
   and account changes across linked apps. Take a private
   [account snapshot](accounts.md#backup-and-restore).
   Make fresh [SQLite backup snapshots](https://www.sqlite.org/backup.html)
   of the campaign and review databases, including every personal file.
   The original two used DELETE journaling at inspection, but import
   and indexing scripts can enable [WAL](https://www.sqlite.org/wal.html).
   Never separate a live database from its journal.
2. Transfer snapshots privately and compare their SHA-256 hashes before
   starting the service. Run `PRAGMA quick_check` on every restored file.
   Compare the table above and the actual review and case counts at freeze.
   Keep Windows intact. Test writes against disposable copies of the
   account and review databases.
3. Test through the HTTPS proxy. Verify anonymous requests require sign-in,
   a User sees only their personal cases, and an Admin can switch between
   shared and personal cases. Test disabled access, password changes and
   cross-app grants with test accounts. Verify assets, each record
   scope, a transaction lookup, reconciliation, a full CSV, saving and
   reopening a finding, report printing and evidence export. Restart and
   verify persistence. Measure memory and latency with concurrent queries
   and a large export. Validate Nginx and the other toolbox routes.
4. Refresh the snapshots if Windows changed during rehearsal. Activate only
   the verified files and keep one active copy of each writable database.
   Back them up together after cutover and test a restore. For future imports or index changes,
   work on a separate copy using explicit Linux `--db` and `--input` paths
   where applicable. Stop readers before switching copies and restart the
   service. CFOR uses [SQLite immutable mode](https://www.sqlite.org/uri.html)
   which skips file locking and change detection.
5. To roll back, block access and stop CFOR on Brad. Preserve any new
   reviews and account changes, coordinate with linked apps and restore
   the prior proxy and dashboard configuration. If Linux accepted edits,
   verify the latest account and review snapshots together on private
   copies before resuming on Windows. Keep the original files until recovery
   is verified. Keep any older build lacking sign-in off the network.
