# CFOR console performance

## Local comparison

Measured on Windows with Python 3.14.5 and SQLite 3.50.4 against the same
read-only 3,192,107-row transaction history. The baseline is the working
source before the refresh, recorded in `0adb8df`. No indexes were added and
no campaign data was rebuilt. The timings below are medians in milliseconds.
They include opening the database, executing the query and formatting its
rows. Browser rendering, CSV transfer time and model calls are excluded.

| Query and filters | Rows | Before | After | New preview |
| --- | ---: | ---: | ---: | ---: |
| Transaction Search, no filters | 5,000 | 14,141 | 53 | 11 |
| Committee Transactions / Transfers, no filters | 5,000 | 1,888 | 260 | 30 |
| Changed / Amended Transaction Chains, filer 20410 | 16 | 2,118 | 6 | 6 |
| Address Search, full address contains `first ave` | 1,718 | 5,205 | 389 | 336 |
| Contributor/Payee Search, two-word name in Auto mode | 10 | 5,606 | 595 | 615 |
| Filer Year Summary, filer 4572 in 2025 | 1 | 212 | 102 | 87 |
| Committee Transaction Reconciliation, calendar 2025 | 3,158 | 119 | 86 | 60 |
| Committee Statement History, no filters | 2,000 | 87 | 70 | 49 |

Full runs used each module's existing maximum. Previews requested 501 rows
to display the first 500 and tell whether more are available. The three
longest baseline queries used two runs each. Other entries and previews
used three. Runs shared the OS file cache. These small samples illustrate
the effect on this machine. They do not predict server latency.

For each row above, SHA-256 digests of the ordered full result including
headers matched the baseline. Each new preview matched the corresponding
prefix and each export iterator matched the complete result. Name matching,
record visibility, amendment counts and sort order are also tested with
temporary SQLite fixtures.

One result intentionally changed. The penalty source had 818 unique case
numbers. The old join expanded 194 cases with multiple filer names into
extra rows, returning 1,034 rows overall. The revised search returned 818
rows, one per source case. All nine source fields were checked against the
penalty table. Transaction counts and dates were checked against the filer
summaries grouped by ID. Name filters also search alternate names for an ID.

## What changed

- Two ordered date lookups replaced a scan of all default transactions.
  Uncached coverage metadata fell from 5,139 to 1.6 ms over three runs.
  The app reads coverage on demand. The Statistics page separately caches
  counts. Both caches use database path, file identity, size and modification
  time. Stop readers before replacing an immutable SQLite file.
- Flask loads templates from the package and reuses compiled templates.
  Production workers discover modules once. Nine warm Flask test-client
  requests gave median home-page times of 8.2 and 1.2 ms, and transaction
  form times of 23.7 and 0.4 ms, before and after respectively.
- Searches use the existing date, normalized text, filer and history indexes.
  Broad searches can use a recent range only if that range supplies the
  entire requested result. Sparse searches fall back to all eligible dates.
  A full-history count still determines whether a chain changed.
- Filer year summaries aggregate once and read unfiltered filer groups in
  order. Reconciliation retains the complete candidate window before
  limiting results. Pattern queries rank candidates before looking up
  details that cannot affect the score. For one activity search, 110
  shared-person queries fell to 10 with identical output.
- Large row searches stream CSV in chunks and release their connections
  on cancellation. The app no longer holds a process-wide last result.
  Ask Database shares the model response within one request and submits
  the displayed SQL for validation on export.

## Verification and remaining costs

Run `python -m pytest -p no:cacheprovider` in the development environment.
The tests use temporary databases. For a timing comparison, use separate
processes for the two revisions, the same read-only campaign file, a
disposable review store and the same form values. Time `module.run(form)`
with `time.perf_counter()` and compare the ordered headers and rows before
comparing `module.preview(form, 501)` and `list(module.export_rows(form))`.

Full-history searches with rare combinations of filters, large sorts,
detector ranking and broad reconciliation windows can still require
substantial reads or working memory. A preview limit cannot safely restrict
the candidate set for those operations. CSV export reruns the query against
the current data. Saved reviews may have changed since the preview.
