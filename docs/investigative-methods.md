# Investigative methods and blinded review

These searches prioritize documents to examine. Similar payments can reflect ordinary party support, expense reimbursements, recurring contracts or a common fundraiser. Keep source filings, working hypotheses and independent corroboration separate. None of the screens determines whether an agreement, reimbursement or violation occurred.

## What to try

Choose **Investigations** on the home page. Each of the three screens supports CSV export, source report IDs, a review label and saving a lead to an investigation. The search uses installed data and requires no model or network connection. Use current, complete transactions and rebuild the committee ledger after imports. Payee matches also need Statement of Organization history.

### Rapid Transfer Review

Try 2024-01-01 through 2024-12-31, a minimum receipt of $1,000 and a maximum interval of seven days. Start with **Concentrated activity** or choose **All matches** and check **Only parallel routes through different committees**. A committee ID can be the source, middle committee or recipient.

[American Means](https://americanmeans.com/pac-patterns) screens federal transactions for rapid onward giving at half to all of an incoming amount. The [Campaign Legal Center](https://campaignlegal.org/update/secret-election-spending-proliferates-through-shell-companies) compared timing, funding concentration and independent business records. CFOR applies the following local screening choices to Oregon committee reports.

1. Require B to report both a receipt from A and a later payment to C coded solely as a cash contribution. The payment must be 50–100% of the receipt. All three committee IDs must differ. Ignore ambiguous pairings and contradictory expense purposes. A missing sender purpose may still warrant checking.
2. Require every receipt component reported by B to precede every disbursement component reported by B. The interval runs from the last receipt component to the first payment component. B’s reports must fall within the selected dates. Counterpart reports can be outside the interval. Inspect all dates individually.
3. Compare the receipt with B’s positive cash contributions, and the payment with B’s positive cash expenditures, including individual donors and vendors. Each denominator covers seven days before the first receipt through seven days after the last payment, even across search boundaries. Count other reports on the same side within 10% of the corresponding amount. These shares omit opening balances and other types of activity.
4. Give greater weight to the smaller of the two shares, timing, amount similarity and reporting support. **Concentrated activity** requires both shares to reach 20%, no close alternatives, both counterpart reports and no split or caution flags. **Check reports first** flags overlapping report dates, possible reversals and context windows beyond the extract. **Wider activity** contains the remaining comparisons. A gap inside the extract may be undetectable.
5. The parallel filter compares otherwise eligible results for the same A, C and B receipt day. At least two different intermediaries must each report an exact amount match with both counterparts, strict ordering, no split and no reversal flag. The amounts can differ across intermediaries. CFOR shows one representative per intermediary by score and displays up to three peer references. A committee filter applies after checking peers. Other filters apply before that check.
6. Compare agreements, donor instructions, scheduled support, invoices, checks and deposits. A shared mailing or fundraising arrangement is worth checking. CFOR does not automatically classify every conduit or joint fundraising committee.

**Investigation Patterns** now gives extra weight to similar two-step amounts with B’s own ordered dates, most strongly within seven days. Both screens check for possible refunds and lost or returned checks up to 180 days later, including the same day. The comparison requires matching filer, counterparty committee, direction-specific subtype and cents. It keeps every potential match, including replacements, with no automatic subtraction. See the [Oregon Campaign Finance Manual, pp. 47–48 and 51](https://sos.oregon.gov/elections/Documents/campaign-finance.pdf#page=47). The 180 days is a search parameter, with less coverage near the end of the extract.

Both screens show direct A-to-C contributions within 30 days either side of B’s payment on two-step paths, up to three examples. Investigation Patterns uses the second group date if B’s expenditure is missing. The checks also compare B’s candidate or controlling candidate names against the other committees on approved statements covering the payment day. These contextual references do not change scores, get added to the primary transaction IDs or count toward the paired amount. Verify names and dated roles independently.

[OPB’s reporting on Portland candidates](https://www.opb.org/article/2024/09/12/think-out-loud-portland-city-council-candidates-donations-campaign-finance/) distinguished reciprocal giving from evidence of an agreement. The [Portland Elections Commission report, p. 44](https://www.portland.gov/smalldonorelections/documents/2024-portland-elections-commission-report-0/download#page=44) explains the role of underlying records inspections. The local public matching program has a different scope from this statewide search.

### Employer Contribution Clusters

Try the same 2024 dates, three names per amount, $100 minimum and **Focused matches**. Review **Wider activity** for regular giving patterns. Choose a recipient to compare more dates.

[The Washington Post](https://www.washingtonpost.com/investigations/louis-dejoy-campaign-contributions/2020/09/06/1187bc2c-e3fe-11ea-8181-606e603bb1c4_story.html) compared equal gifts on the same day among people reporting the same employer and interviewed people familiar with payroll. [TIME later reported](https://time.com/6263424/louis-dejoy-trump-election-postal-reform/) that federal investigations closed. A [separate Justice Department case](https://www.justice.gov/archives/opa/pr/two-virginia-businessmen-plead-guilty-illegally-reimbursing-campaign-contributions) illustrates the importance of independent evidence of actual reimbursement.

CFOR requires individual cash contributions, a usable reported employer, distinct normalized names, exact cents, a common transaction date and one recipient. It excludes corrected dates and unclear employment flags. Different amounts can appear together when each independently qualifies. The wider comparison includes other employers, smaller contributions and frequent giving. Names and employers can be incomplete or ambiguous. Check event invitations, suggested amounts, batch filing, regular deductions and refunds. Independent documentation would be necessary to establish who supplied the funds.

### Payee and Committee Role Matches

Try a calendar year, $1,000 in total payments and two distinct payment days. Examine reports with reimbursement wording separately. Choose a committee to compare up to 1,830 days.

[CNN’s KFile investigation](https://kvia.com/politics/cnn-us-politics/2021/07/16/porsches-gucci-rings-and-billions-of-robocalls-inside-the-pac-operation-that-raised-millions-by-impersonating-donald-trump/) compared payments to PAC operators with overall spending. [The Oregonian](https://projects.oregonlive.com/polluted-by-money/part-4) compared campaign expenses with independently documented allowances and duties. [Zhao Li’s research, section 3.3](https://www.law.nyu.edu/sites/default/files/Zhao%20Li_Lemons%20in%20the%20Political%20Marketplace-1.pdf#page=14) describes the difficulty of distinguishing people with similar names.

CFOR compares individual payee names using case and spacing adjustments only. It requires a single approved original or amended statement covering the whole transaction day. Roles include candidate, controlling candidate, director, chief petitioner, treasurer and account signer. The ranking considers payment days, total amount and share of valid positive cash expenditures. Treasurer entries consistently described as filing or bookkeeping services receive one quarter of their initial score. Reimbursement wording can miss unmarked reimbursements or include other repayments. Check contracts, invoices, work performed, independent approvals and underlying purchases. The [Oregon manual, pp. 58–59](https://sos.oregon.gov/elections/Documents/campaign-finance.pdf#page=58) distinguishes reimbursements from the underlying expense. CFOR does not compare legislative allowances automatically.

## Blinded assessment

The original packet compared the first 20 results for each of ten busy committees in 2024, with three random lower-ranked controls per committee and version. The committees were selected by outbound report volume. The [review script](../scripts/review_leads.py) grouped identical evidence within each panel and supplied both reporters when available. One AI reviewer assessed all 382 shuffled items with rank and version hidden. The reviewer knew the design of the software. Supplemental checks used the same transaction purposes, descriptions and nearby amounts on both sides. Some descriptions name a committee. No personal saved cases were used.

A **Follow up** needed a concrete next question, generally a tightly timed exact match supported on both sides with few alternatives, or a repeated sequence. **Interesting** allowed timing, purpose or reporting limitations worth resolving. Both count as useful. **Explained** includes low-specificity coincidences and plausible ordinary explanations, even when the real explanation is unknown. **False positive** means the reports failed the particular ordered cash-path interpretation, including in-kind activity or same-day ordering. Repeated positions after the first occurrence in a list counted as duplicates. The judgments are qualitative. They are neither fraud labels nor an estimate of accuracy across all committees.

| Result across 10 lists | Original 1529f78 | Revised b11df4e | After this review |
|---|---:|---:|---:|
| Useful in first 5 per list | 6 / 50 | 9 / 50 | 15 / 50 |
| Useful in first 10 per list | 8 / 100 | 14 / 100 | 26 / 100 |
| Useful in first 20 per list | 11 / 200 | 27 / 200 | 37 / 200 |
| Follow up | 3 | 8 | 11 |
| Interesting | 8 | 19 | 26 |
| Explained or weak | 101 | 172 | 163 |
| Unsupported cash-path interpretation | 47 | 1 | 0 |
| Within-list duplicates | 41 | 0 | 0 |

The original comparison is the main result. The labels were saved before opening the scoring key. Useful positions rose from 5.5% to 13.5%, an eight percentage point gain. Six panels improved and four tied. Four previously useful paths fell outside the revised top 20, including one follow-up. None of the 60 sampled lower positions was rated useful. They are too sparse to estimate recall. The ten panels are correlated and unrepresentative of quieter committees.

The last column reuses the same committees after development informed by these judgments. Of 200 positions, 172 matched earlier evidence in their panel. The reviewer assessed the 28 unseen positions shuffled with 28 new lower-ranked items before opening their key. Eight of the 28 new positions and none of these controls were rated useful. One strong path appeared in two panels, leaving 36 distinct useful report sets, including ten distinct follow-ups. This is a development check. A separate cycle and independent human reviewers would give a better estimate of future performance.

## Validation on the installed data

The installed extract ends August 24, 2026. Statewide 2024 checks used the default thresholds with the result limit raised to 500. Repeated times are medians of three local searches after setup, excluding browser rendering.

| Screen | 2024 results | Warm median |
|---|---|---:|
| Rapid Transfer Review | 430 pairings, 196 grouped results, 5 concentrated | 114 ms |
| Employer Contribution Clusters | 41 groups, 6 focused, 712 reports | 828 ms |
| Payee and Committee Role Matches | 55 groups, including 24 downweighted for filing services | 593 ms |

The initial transfer search took about 5.5 seconds including the in-memory comparison ledger. Each of the 430 intermediary pairs was checked against reported amounts, dates and both independently summed denominators. The parallel filter returned two routes in 2024 and none in 2023 or 2025 at the same thresholds. In the full ledger, 2,290 cash reports had possible reversal matches. Of 1,722 potential reversal reports, 556 fit multiple cash reports. This is why the app does not net them automatically.

The employer check reconciled 712 report IDs to the source data. The role check verified payment amounts, IDs and period spending totals in 2024 and 2025. A separate 2024 run found 38 groups with reimbursement wording. These counts describe what the screens selected. No fraud detection rate can be calculated from them.
