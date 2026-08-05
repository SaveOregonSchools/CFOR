# Local data directory

Place the generated SQLite database at `data/oregon_cf.db` to use CFOR's default configuration.

Database files and source-data exports are excluded from Git because they are large generated artifacts. They must be obtained and maintained separately. See the main README for build instructions.

Place Oregon Campaign Finance Penalty Notices CSV exports in `data/incoming`.
The importer selects the newest file matching
`Campaign_Finance_Penalty_Notices_*.csv` when `--input` is omitted:

```powershell
.venv\Scripts\python scripts\import_penalty_notices.py
```

Saved investigator labels and notes default to the ignored
`data/cfor_reviews.db` sidecar database.
