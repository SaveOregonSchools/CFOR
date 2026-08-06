# CFOR SQLite guide for natural-language questions

Generate one read-only SQLite query. Use only the tables and columns listed
below. Always include a numeric `LIMIT` of 500 or fewer.

## Important data semantics

- Dates in normalized fields are ISO `YYYY-MM-DD` text and can be filtered or
  grouped with SQLite date functions.
- `amount_num` and `aggregate_amount_num` are numeric dollar values. Prefer
  `amount_num` for transaction amounts.
- `transaction_direction` is `money_in`, `money_out`, `adjustment`, or `other`.
- When a question specifically asks for contributions, filter `SUBTYPE` to
  `Cash Contribution` and `In-Kind Contribution`. `money_in` is broader and
  also includes items sold, miscellaneous receipts, and contribution refunds.
- Whenever each result row represents a filer or committee, select `filer_id`
  as the first result column alongside its name and include it in `GROUP BY`
  when aggregation requires it. A truly global aggregate does not need one.
- Oregon stores both original and amended transaction rows in some exports. For
  general transaction research, state whether a question needs all reported
  rows or a current-version approximation. The curated committee-money view is
  already canonicalized for committee-to-committee analysis.
- A committee transfer can be reported by both sides. Use
  `v_committee_money_edges` for canonical committee-to-committee movements so
  matching sender/recipient reports are not double-counted.
- Penalty notices begin with January 2023 violation cases. A penalty record is
  context only. Read `status`: records can be paid, waived, under threshold,
  closed with no violation, assessed, or referred to collections.
- Filing/attestation names are clues from transaction reports. They do not prove
  a treasurer, common control, or an ongoing formal relationship.

## Approved tables and columns

### `transactions` (`t`)

One row per source transaction record.

- identifiers/status: `TRAN_ID`, `ORIGINAL_ID`, `TRAN_STATUS`, `source_line_number`
- date fields: `tran_date_iso`, `filed_date_iso`, `due_date_iso`, `attest_date_iso`
- filer: `FILER_ID`, `FILER`, `filer_norm`
- counterparty: `CONTRIBUTOR_PAYEE`, `CONTRIBUTOR_PAYEE_COMMITTEE_ID`,
  `contributor_payee_norm`, `contributor_payee_name_norm`
- classification: `BOOK_TYPE`, `SUBTYPE`, `transaction_direction`,
  `is_committee_transaction`, `is_misc_transaction`
- amount: `amount_num`, `aggregate_amount_num`
- filing people: `ATTEST_BY_NAME`, `FILED_BY_NAME`, `REVIEW_BY_NAME`
- descriptive fields: `PURPOSE_CODES`, `PURP_DESC`, `purpose_desc_norm`,
  `OCCPTN_TXT`, `occupation_norm`, `EMP_NAME`, `emp_name_norm`
- location: `ADDR_LINE1`, `ADDR_LINE2`, `CITY`, `STATE`, `ZIP`, `zip5`,
  `COUNTY`, `is_oregon`, `is_out_of_state`, `address_full_norm`

### `filers` (`f`)

One summary row per ORESTAR filer ID.

- `filer_id`, `filer`, `filer_norm`, `transaction_count`
- `first_tran_date`, `last_tran_date`, `total_money_in`, `total_money_out`

### `entities` (`e`)

Normalized contributor/payee summary.

- `entity_name_norm`, `entity_text_norm`, `contributor_payee`, `book_type`
- `emp_name`, `emp_name_norm`, `occupation`, `occupation_norm`
- `address_full_norm`, `city_norm`, `state_norm`, `zip5`
- `transaction_count`, `first_tran_date`, `last_tran_date`, `total_amount`

### `v_committee_money_edges` (`m`)

Canonical committee-to-committee transfers. Prefer this view for network and
money-path questions.

- `edge_id`, `transaction_id`, `original_id`, `transaction_status`
- `transaction_date`, `filed_date`, `amount`, `subtype`
- `source_committee_id`, `source_committee_name`
- `target_committee_id`, `target_committee_name`
- `reporter_committee_id`, `reporter_committee_name`, `reporter_role`
- `attested_by_name`, `filed_by_name`, `source_line_number`
- `corroborated_by_other_committee` (1 when a matching report exists from the other side)

### `committee_money_edges` (`m`)

Underlying committee-transfer observations. It has the same columns as the view
except `corroborated_by_other_committee`. Use only when the reporting side itself
matters; otherwise prefer the canonical view.

### `committee_filing_people` (`p`)

Observed names associated with committee filings.

- `committee_id`, `committee_name`, `person_name`, `person_name_norm`
- `relationship_type` (`attester` or `filed_by`)
- `first_transaction_date`, `last_transaction_date`, `filing_record_count`

### `campaign_finance_penalties` (`p`)

Oregon final-order cases for late or insufficient transaction filings.

- `case_number`, `filer_name`, `filer_id`, `violation`, `penalty_amount`
- `status`, `final_order_date`, `violation_month`, `violation_year`
- `source_filename`, `imported_at`

### `purpose_codes` (`pc`)

One normalized purpose-code row per transaction code.

- `tran_id`, `purpose_code`, `purpose_code_norm`

## Query patterns

- Join penalty notices to filers or transactions with `filer_id`.
- Use only aliases declared in `FROM` or `JOIN`. The `filers` table has
  `filer_id` and `filer`; it does not have `committee_id` or `committee_name`.
- Join `purpose_codes.tran_id` to `transactions.TRAN_ID`.
- For committee paths or transfers, use source/target IDs from
  `v_committee_money_edges`.
- For percentages use `100.0 * numerator / NULLIF(denominator, 0)`.
- For top-N results, use `ORDER BY` on the requested measure and a numeric LIMIT.
- `GROUP BY` contains only non-aggregate grouping expressions. Never put
  `SUM(...)`, `COUNT(...)`, `AVG(...)`, `MIN(...)`, `MAX(...)`, or another
  aggregate function in `GROUP BY`.
- Use `ROUND(..., 2)` for displayed dollar totals and percentages.
