# Research and investigation guide

## Asking questions

Open **Ask the Campaign Finance Database**. Research is the default. Start with one question, check the Research scope above the results, and use the actual filer IDs when several committees share a name.

| Question | How to read the result |
|---|---|
| Top 10 committees by cash contributions received in 2025 | Ranked by filer ID. Cash excludes in-kind contributions and refunds. Omit “cash” to include in-kind contributions. |
| Which of those had penalties? | With **Continue this search** checked, retains the previous ranked IDs and dates. Cases use the final order date. Check status before interpreting the amount. |
| Filer 416 cash expenditures of at least $1,000 by payee in 2025 | Applies the threshold to individual reports before grouping. A normalized payee name can combine different people. |
| Compare amendments for filer 416 in 2025 | Pairs a current transaction with its original where available. The period applies to the current transaction date. |
| What moved between PAC 1 and PAC 2 in 2025? | Replace the example IDs. Both directions are included. Compare the reported sides separately. A group needs at least one report in the period. |

Research also supports donor rankings, gross receipts and disbursements, committee-reported payments and receipts, and specific penalty statuses. When one committee is the subject, use “filer 416” or quote its exact name. Use one year or a continuous ISO date interval. Ask for one result at a time. Uncheck **Continue this search** or select an example to start over.

Recognized requests use bound SQLite queries with zero model calls. For unfamiliar wording the configured model can propose one topic or ask for clarification. CFOR decides which data, dates, IDs and computations to use. Unsupported qualifiers may require rephrasing or advanced SQL. Always check the period, reporting side and amount definition.

**Generate SQL** lets Qwen propose a query. **Manual SQL** uses the tables you name. Both enforce read-only execution and final LIMIT bounds. Advanced mode shows the SQL so you can inspect the grouping and filters. A validated SQL statement can still answer the wrong question. Use Research for grouped transfers. The historical view `v_committee_money_edges` suppresses some equal same-day reports and includes noncash activity.

### Operations

- Research exports use a random session-bound reference to the exact answer. Answers are limited to 500 rows and approximately 8 MiB each. Up to 64 answers and approximately 48 MiB are retained for 30 minutes per process. A restart, eviction, expired session or changed database can require a rerun. Ask uses a random process secret unless the environment supplies `CFOR_SECRET_KEY`.
- Run one application process with enough threads to handle a cancellation request while a search is in progress. Multiple processes need shared storage or session affinity and a shared secret. Cancellation discards the response. An in-flight Ollama request may finish on the server.
- The comparison ledger is built from the installed committee reports in process memory when first used. The test machine took about five seconds to build the indexes. Subsequent searches reuse them. An immutable database must stay unchanged while open. Stop readers before swapping database releases. The existing ledger requires no schema migration.
- Model-assisted topic selection sends the question and topic guide. Generate SQL can send a schema guide, the question, a draft and its error. The separate optional evidence brief sends selected evidence to the configured Ollama endpoint. Use trusted endpoints. Only a bounded sample of large cases goes into a brief.

## Reviewing leads

**Committee Transaction Reconciliation** compares cash expenditures and contributions with explicit directed IDs and amounts rounded to cents. Unique reciprocal pairs take precedence. The default window is seven days. A different date is a possible match. Two expenditures can also explain one receipt, or two receipts one expenditure, if all three dates fit the window and the parts do not have competing assignments. Direct searches can choose a different window. Matching includes candidates outside the selected dates before applying filters or limits.

Two $1,000 expenditures and a $2,000 receipt now appear together as a possible combined report. Each side totals $2,000. Repeated equal payments are preserved. A third possible component keeps the group unresolved. The algorithm does not search arbitrary combinations or infer missing IDs. It cannot establish that reports describe the same payment.

The pattern modules use the seven-day comparison and assign a tentative group its earliest report date. A later report may fall outside a selected interval. A payment can be for goods or services. Check purpose codes and the transaction timeline. In-kind activity, refunds and other subtypes stay available through the source searches.

- **Investigation Patterns** ranks return flows, two-step paths and cycles. Recurring two-step paths require at least two disjoint reporting periods for the same committees, chronologically ordered payments, at least 90% amount similarity within each instance and no more than 30 days between payments. Common outgoing amounts, contrary purposes and ambiguous links are screened out of recurrence. Same-day order is unknown.
- **Committee Activity Patterns** groups overlapping bursts and compares matching calendar periods. It prefers up to three prior years of the same parity, then the preceding three years. It reports missing activity and uses active comparison periods. Partial coverage can still affect the comparison.
- **Coordination Patterns** distinguishes payments from unique participants. Competing explanations for the same payouts and widely shared filing names receive less weight. Shared names, similar amounts and timing alone cannot trace dollars, establish identity or prove an agreement.
- **Reporting & Compliance Review** compares the recorded dates on the original when available. The material-change check compares original and current reports. The revised-ID or purpose check compares the current amendment to its explicitly linked complete predecessor in the same chain. A change can be a coding correction. Compare the entire chain for intermediate changes.
- **Oregon Law Review** keeps the existing supported dates and citations. Targeted checks can display incomplete evidence separately, including a single payment when the annual aggregate is missing. The branch makes no new legal determination.

Start with the **Money-flow leads** queue to concentrate on supported patterns. **Possible reporting explanations** includes tentative date or split matches. **Insufficient information** highlights conflicting, one-sided or uncertain evidence. The interest score is a heuristic ranking, never a probability. Each result explains its ranking, evidence quality and a next check. Expand it to inspect report IDs or save a finding. Use **Show all result columns** or export for detail. Overlapping alternatives can be viewed separately. Large searches screen up to 12,000 candidates per path type and 10,000 per coordination type before grouping. Narrow the interval to review more.

Case totals and graphs distinguish each reporting side. The paired sum counts supported or tentative pairs once. Incomplete, unresolved and historical records have separate labels. The CSV includes findings, source reports, group comparisons and contextual records. Do not total the amount column across record types. Existing brief text reflects the evidence and rules when it was generated.

## Local validation

Baseline commit `1529f78`, Python 3.14.5, SQLite 3.50.4 on Windows. Tests used temporary review files. Only synthetic questions and synthetic brief evidence went to Qwen 3.5 9B. No real saved findings were examined. These measurements describe this machine and release.

All 217 automated tests passed. Browser checks covered 25 pages at 16 widths from 320 to 1,920 pixels. The workflow checks included a follow-up question, CSV export, cancellation, both lead displays and saving evidence to a temporary case. A wheel build and content check verified that the new modules, rules and templates ship with the application.

### Ask

| Route on the same 16 synthetic questions | Exact checks passed | Median time | Model calls including repairs |
|---|---:|---:|---:|
| Original SQL generation | 4/16 | 2,115 ms | 19 |
| Revised advanced generation, final run | 12/16 | 3,305 ms | 24 |
| Research, final run | 16/16 | 0.83 ms | 0 |

The deliberately difficult fixture includes duplicate filer names, a refund, a split receipt, a report-date offset and separate sender and recipient questions. Checks compare expected row count, order and required values, ignoring extra columns and aliases. A returned list of source observations fails a test expecting grouped payments. An error or clarification also counts as a miss when a result is expected. The first ten questions were stress cases, then six simpler cases were added. The original model was warm for the 16-question run. Model output varies. Another run of revised advanced SQL passed 12/16 with a 2,388 ms median and 20 calls. Extra validation and repair can slow that mode. None of these percentages estimates general Qwen accuracy.

Direct topic selection improved from 6/16 with the initial short topic prompt to 16/16 after adding paired examples, with a 260 ms median. A separate set of 12 paraphrases scored 11/12. The model classified “How much was raised by each filer?” as totals, where the expected topic was contributions. Specify gross receipts or contributions. The 16 Research questions normally bypass this classifier.

The separate offline suite passed 24/24 on each of 11 passes, including six intentional clarifications per pass. Repeated median and 95th percentile were 1.22 and 1.59 ms. The tiny test databases measure routing and result correctness. Real searches can cost more.

| Installed data, five repeated runs after first use | Median Research time |
|---|---:|
| 2025 top ten by cash contributions | 380 ms |
| 2025 filer 416 cash expenditures of at least $1,000 by payee | 2.6 ms |
| 2025 top ten by committee cash receipts | 15 ms |
| 2025 filer 416 amendment comparisons | 5.1 ms |
| 2025 penalty cases | 2.2 ms |

The top committee receipt in that ranking is $1,208,352.82. The previous transfer view summed the possible sender and recipient pair to $2,416,705.64. A separate live test of a synthetic Qwen evidence brief described the two $1,000 reports and one $2,000 receipt as a tentative $2,000 pairing.

### Investigation screens

The installed ledger covers February 6, 2006 through August 24, 2026. All 210,185 eligible cash report IDs appeared exactly once in group membership. Recomputing both side totals in cents found zero discrepancies. There were 18,347 same-day pairs, 42,842 possible different-date pairs, 38 potential two-to-one combinations, 2,789 ambiguous reports, 686 reports lacking a known filer and 84,218 unmatched reports.

The sample selected the ten committees with the largest outbound row counts in the original view for calendar 2024. Three passes per version measured retrieving and ranking candidates before browser formatting or personal exclusions. The in-memory ledger took 5.08 seconds to build once, outside the warm timings.

| Metric | Original | Revised |
|---|---:|---:|
| Median candidate search and ranking | 146.68 ms | 50.02 ms |
| Average time for ten searches after setup | 2.92 s | 0.63 s |
| Displayed positions, up to 50 per committee | 500 | 499 |
| Repeated ordered paths after normalizing report groups | 138 | 0 |
| Results containing an in-kind leg | 83 | 0 |
| Paths entirely on one day | 19 | 2 |

One revised list contained only 49 independent results. Of 499 results, 120 were in the money-flow queue, 324 were potential reporting explanations and 55 lacked sufficient information. One recurring sequence surfaced. The counts measure repeated evidence and classification. They cannot establish what fraction a researcher will find useful.

| Full-data screen before interface limits | Original | Revised |
|---|---:|---:|
| Material original-to-current changes | 0 | 10,701 |
| Of these, amount changes of at least $100 | 0 | 2,078 |
| Linked committee ID or purpose revisions | Unavailable | 1,755 |
| Seven-day delay screen | 96,267 | 79,138 |
| Filing clusters of at least ten | 1,647 | 1,399 |
| Contributor details in the supported rules period | 1,305 | 315 |

The linked revision screen includes 107 changed committee IDs and overlaps the original-to-current screen. Do not add the counts. The 990 contributor-detail rows without a reported annual aggregate remain available in the targeted check. The reduced count reflects a change in evidence requirements. It does not establish compliance.

### Reproducing the measurements

Use the project's virtual environment. For comparisons, supply trusted copies of `ask_database.py` and `investigation_patterns.py` from the baseline commit, retaining the baseline schema guide at its usual relative path. The two benchmark options that load baseline Python files execute that source.

```powershell
python -m pytest
python scripts/benchmark_ask.py
python scripts/compare_ask_routes.py
python scripts/compare_ask_routes.py --live-model --baseline-module exports/benchmark-1529f78/src/cfor/queries/ask_database.py
python scripts/benchmark_investigations.py --repeats 3 --check-reporting --baseline-module exports/benchmark-1529f78/src/cfor/queries/investigation_patterns.py
```

The optional human evaluation compares top-20 lists without showing which version generated each item. It samples additional results below the cutoff and uses a temporary review store. The CSV contains public transaction IDs and anonymous committee labels. Keep the comparison key separate until scoring.

```powershell
python scripts/review_leads.py prepare --baseline-module exports/benchmark-1529f78/src/cfor/queries/investigation_patterns.py --committees 191 275 --years 2023 2024 --controls 3 --output exports/new-review
python scripts/review_leads.py score exports/new-review
```

Label only the label column in `blind.csv` using Follow up, Interesting, Explained, False positive, Duplicate or Unreviewed. Leaving it blank counts as unreviewed. Scoring reports useful results per list, duplicate positions, below-cutoff controls and previously useful paths lost. The original 382-item comparison received a [blinded AI review](investigative-methods.md). The original packet remains available for independent human review.
