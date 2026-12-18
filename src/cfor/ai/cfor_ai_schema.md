# CFOR SQLite guide for natural-language questions

Generate one read-only SQLite query. Use only the tables and columns listed
below. Always include a numeric `LIMIT` of 500 or fewer.

## Important data semantics

- Dates in normalized fields are ISO `YYYY-MM-DD` text and can be filtered or
  grouped with SQLite date functions. `tran_date_iso` is the audited effective
  date used for analysis; `TRAN_DATE` and `tran_date_source_iso` preserve the
  source value and its literal parsed form.
- `amount_num` and `aggregate_amount_num` are numeric dollar values. Prefer
  `amount_num` for transaction amounts.
- `transaction_direction` is `money_in`, `money_out`, `adjustment`, or `other`.
- For cash contributions use only `SUBTYPE = 'Cash Contribution'`. For in-kind
  contributions use only `SUBTYPE = 'In-Kind Contribution'`. Unqualified
  contributions include both. Gross receipts use `transaction_direction = 'money_in'`
  across all subtypes including items sold, miscellaneous receipts and refunds.
- Whenever each result row represents a filer or committee, select `filer_id`
  as the first result column alongside its name and include it in `GROUP BY`
  when aggregation requires it. A truly global aggregate does not need one.
- Use `v_transactions_analysis` for ordinary transaction research, counts,
  totals, and comparisons. It contains one current, non-deleted, Complete row
  per transaction chain. Use a broader scope only when the question explicitly
  asks about filing status, deleted records, amendments, or source history.
- `TRAN_STATUS`/`source_status_code` describe lifecycle (`Original`, `Amended`,
  or `Deleted`). `source_process_status`/`source_process_status_code` separately
  describe processing (`Complete`, `Filed`, `Insufficient/Statutory`, or
  `Insufficient/General`). Never treat these as one status dimension.
- Resolve the current version before excluding a terminal `Deleted` row. Do not
  filter deletions out of an all-version relation and then choose the latest
  remaining row, because that revives a deleted transaction.
- `chain_integrity_flags = 'orphan_history_reference'` means the row names a
  predecessor transaction that is absent from the supplied source extract. It
  is a provenance warning, not evidence that the importer dropped the row, and
  it does not by itself exclude the chain from current/default results.
- The immutable raw table retains source text. Clean transaction relations may
  repair Windows punctuation for display and expose the repair counts and
  quality flags; this does not alter the raw record.
- Committee cash can be reported twice, on different dates or in installments.
  Use `committee_money_edges` and restrict the reporting side. For recipient
  receipts use `reporter_role='target'` and `subtype='Cash Contribution'`.
  For sender payments use `reporter_role='source'` and `subtype='Cash Expenditure'`.
  An expenditure can be a purchase. Never sum both reports as separate transfers.
- Penalty notices begin with January 2023 violation cases. A penalty record is
  context only. Read `status`: records can be paid, waived, under threshold,
  closed with no violation, assessed, or referred to collections.
- Filing/attestation names and Statement of Organization roles are historical
  clues. They do not prove common control or an ongoing formal relationship.
- Statement effective and expiration timestamps describe the supplied approved
  snapshots. They do not establish when the underlying reportable change occurred.

## Approved tables and columns

### Transaction scope relations

These relations expose the same clean transaction columns but intentionally
represent different row scopes:

- `v_transactions_analysis` (`t`): preferred analysis scope; one current,
  non-deleted, Complete row per chain.
- `v_transactions_active`: one current, non-deleted row per chain, including
  non-complete processing statuses.
- `v_transactions_current_all`: one terminal row per chain, including deletion
  tombstones and non-complete rows.
- `transactions`: compatibility/default-visible view containing one current,
  Complete, non-deleted row per chain; equivalent in scope to
  `v_transactions_analysis`.
- `transactions_non_deleted`: one current, non-deleted row per chain,
  including non-complete rows; equivalent in scope to `v_transactions_active`.
- `transactions_all` (`ta`): every clean source version, including deleted,
  superseded, and non-complete rows. Use for lifecycle and amendment research.

Common transaction columns:

- identifiers: `source_record_id`, `TRAN_ID`, `ORIGINAL_ID`,
  `source_transaction_history_id`
- source provenance: `source_filename`, `source_file_order`,
  `source_record_number`, `source_line_number`, `source_line_end_number`,
  `source_format`, `source_encoding`
- lifecycle/processing: `TRAN_STATUS`, `source_status_code`,
  `source_process_status`, `source_process_status_code`, `is_deleted`,
  `is_complete`
- version scope: `version_count`, `version_rank`, `is_current_version`,
  `is_superseded`, `is_active_current`, `is_default_visible`,
  `chain_integrity_flags`
- date fields: `TRAN_DATE`, `tran_date_source_iso`, `tran_date_iso`,
  `filed_date_iso`, `due_date_iso`, `attest_date_iso`,
  `source_update_date_iso`
- date audit: `tran_date_was_corrected`, `tran_date_quality`,
  `tran_date_correction_method`, `tran_date_correction_confidence`,
  `tran_date_correction_note`
- filer: `FILER_ID`, `FILER`, `filer_norm`
- counterparty: `CONTRIBUTOR_PAYEE`, `CONTRIBUTOR_PAYEE_COMMITTEE_ID`,
  `contributor_payee_norm`, `contributor_payee_name_norm`
- classification: `BOOK_TYPE`, `SUBTYPE`, `source_transaction_type`,
  `source_transaction_type_code`, `source_subtype_code`,
  `transaction_direction`, `is_committee_transaction`, `is_misc_transaction`
- amount: `amount_num`, `aggregate_amount_num`
- filing people: `ATTEST_BY_NAME`, `FILED_BY_NAME`, `REVIEW_BY_NAME`
- descriptive fields: `PURPOSE_CODES`, `PURP_DESC`, `purpose_desc_norm`,
  `source_note`, `source_payment_method`, `OCCPTN_TXT`, `occupation_norm`,
  `EMP_NAME`, `emp_name_norm`
- location: `ADDR_LINE1`, `ADDR_LINE2`, `CITY`, `STATE`, `ZIP`, `zip5`,
  `COUNTY`, `source_country`, `is_oregon`, `is_out_of_state`,
  `address_full_norm`
- quality: `quality_flags`, `has_amount_issue`, `text_repair_count`,
  `text_undefined_byte_count`

### `transactions_raw` (`r`)

Immutable source records. Use only to verify provenance or literal source text;
prefer a clean scope above for analysis.

- provenance: `source_record_id`, `source_filename`, `source_file_order`,
  `source_record_number`, `source_line_number`, `source_line_end_number`,
  `source_format`, `source_encoding`
- source identity/status: `TRAN_RSN`, `TRAN_RSN_ORIG`, `TRAN_HIST_RSN`,
  `CESTAT_CD`, `STAT_DESCR`, `PROCSTAT_CD`, `PROC_STATUS_DESCR`
- source transaction values: `TRAN_DATE`, `TRAN_AMT`, `AGATE_AMT`,
  `FILER_ID`, `FILER_NAME`, `CONT_PAYEE_NAME`, `CONT_CMITEE_ID`,
  `TRANTYPE_CD`, `TRANTYPE_DESCR`, `SUBTYPE_CD`, `SUBTYPE_DESCR`,
  `NOTE_TXT`, `UPDATE_DATE`

### `source_file_manifest`

One provenance row per input file, including its absolute source path, file
size, SHA-256 digest, exact header status, format, encoding, delimiter,
quote character, and validated/importable row counts.

### `transaction_date_corrections` (`dc`)

One audit row for each transaction-date issue found during import. The original
value is never overwritten.

- identity/provenance: `source_record_id`, `tran_id`, `original_id`,
  `source_filename`, `source_line_number`
- date decision: `original_value`, `original_iso`, `effective_iso`,
  `correction_applied`, `method`, `confidence`, `evidence_tran_id`, `note`

### `transaction_date_field_issues` (`di`)

Audit rows for invalid or implausible non-transaction date fields. Raw values
are retained; a normalized effective value changes only for an explicitly
reviewed row-context correction.

- `date_issue_id`, `source_record_id`, `tran_id`, `field_name`, `raw_value`,
  `parsed_iso`, `effective_iso`, `correction_applied`, `method`, `confidence`,
  `evidence`, `issue_type`, `note`

### `filers` (`f`)

One summary row per combination of ORESTAR filer ID and recorded name.
An ID can have multiple names. Use COUNT(DISTINCT f.filer_id) to count IDs.

- `filer_id`, `filer`, `filer_norm`, `transaction_count`
- `first_tran_date`, `last_tran_date`, `total_money_in`, `total_money_out`

### `entities` (`e`)

Normalized contributor/payee summary.

- `entity_name_norm`, `entity_text_norm`, `contributor_payee`, `book_type`
- `emp_name`, `emp_name_norm`, `occupation`, `occupation_norm`
- `address_full_norm`, `city_norm`, `state_norm`, `zip5`
- `transaction_count`, `first_tran_date`, `last_tran_date`, `total_amount`

### `v_committee_money_edges` (`m`)

Legacy view for manual inspection only. Same-date, same-amount matches can
hide repeated payments or leave mirrored reports. Never use for generated SQL.

- `edge_id`, `transaction_id`, `original_id`, `transaction_status`
- `transaction_date`, `filed_date`, `amount`, `subtype`
- `source_committee_id`, `source_committee_name`
- `target_committee_id`, `target_committee_name`
- `reporter_committee_id`, `reporter_committee_name`, `reporter_role`
- `attested_by_name`, `filed_by_name`, `source_line_number`
- `corroborated_by_other_committee` (1 when a matching report exists from the other side)

### `committee_money_edges` (`m`)

Underlying committee observations. It has the same columns as the view except
`corroborated_by_other_committee`. Use exactly one reporting side for totals.

### `committee_filing_people` (`p`)

Observed names associated with transaction filings and organization statements.

- `committee_id`, `committee_name`, `person_name`, `person_name_norm`
- `relationship_type` (`attester`, `filed_by`, or `statement_role`)
- `relationship_detail`, `source_type`
- `first_transaction_date`, `last_transaction_date`, `filing_record_count`

### `committee_statements` (`s`)

One row per approved Statement of Organization snapshot in the imported extract.

- `statement_id`, `committee_id`, `committee_name`, `committee_type`, `status`
- `statement_type`, `effective_at`, `expiration_at`
- `election`, `office_district_position`, `candidate_party`
- `source_filename`, `source_first_row_number`

Use `v_current_committee_statements` for snapshots with no recorded expiration.

### `committee_statement_people` (`sp`)

Deduplicated named roles attached to organization-statement snapshots.

- `statement_person_id`, `statement_id`, `person_name`, `person_name_norm`
- `role`, `source_first_row_number`, `source_occurrences`

### `v_committee_statement_history` (`sh`)

Organization-statement snapshots joined to their named roles. It combines the
columns above except the two row-number identifiers.

### `campaign_finance_penalties` (`p`)

Oregon final-order cases for late or insufficient transaction filings.

- `case_number`, `filer_name`, `filer_id`, `violation`, `penalty_amount`
- `status`, `final_order_date`, `violation_month`, `violation_year`
- `source_filename`, `imported_at`

### `purpose_codes` (`pc`)

One normalized purpose-code row per transaction code.

- `tran_id`, `purpose_code`, `purpose_code_norm`

## Query patterns

- For penalty cases use `p.case_number` and the name from the notice.
  Joining `filers` directly by `filer_id` can duplicate transactions or penalties.
  Use EXISTS for name filters or group the summaries by ID before joining.
- Use only aliases declared in `FROM` or `JOIN`. The `filers` table has
  `filer_id` and `filer`; it does not have `committee_id` or `committee_name`.
- Join `purpose_codes.source_record_id` to a transaction scope's
  `source_record_id`. The legacy `purpose_codes.tran_id`/`TRAN_ID` join remains
  available when `source_record_id` is absent.
- For comparing both sides of a committee transfer, use Research.
- For percentages use `100.0 * numerator / NULLIF(denominator, 0)`.
- For top-N results, use `ORDER BY` on the requested measure and a numeric LIMIT.
- `GROUP BY` contains only non-aggregate grouping expressions. Never put
  `SUM(...)`, `COUNT(...)`, `AVG(...)`, `MIN(...)`, `MAX(...)`, or another
  aggregate function in `GROUP BY`.
- Use `ROUND(..., 2)` for displayed dollar totals and percentages.
