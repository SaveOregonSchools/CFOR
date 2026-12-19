# Local data directory

Place the generated SQLite database at `data/oregon_cf.db` to use CFOR's default configuration.

Database files and source-data exports are excluded from Git because they are large generated artifacts. They must be obtained and maintained separately. See the main README for build instructions.

For a multi-part Secretary of State transaction extract, point
`scripts/build_database.py --input` at the directory containing all parts and
build to a new filename first. The builder stores an exact file manifest,
preserves all raw source rows, and writes its QA/date-audit files beside the
requested database before the new file is promoted. Pass the current database
with `--supplemental-from data\oregon_cf.db` to carry penalty notices and
Statement of Organization source tables into the rebuilt database.

Place Oregon Campaign Finance Penalty Notices CSV exports in `data/incoming`.
The importer selects the newest file matching
`Campaign_Finance_Penalty_Notices_*.csv` when `--input` is omitted:

```powershell
.venv\Scripts\python scripts\import_penalty_notices.py
```

Place Oregon Statement of Organization public-records CSV exports in
`imports/Statements`. The importer selects the newest CSV when `--input` is
omitted and rebuilds the derived committee-person data by default:

```powershell
.venv\Scripts\python scripts\import_statements_of_organization.py
```

The web service requires an absolute `CFOR_REVIEWS_DB_PATH` outside the
checkout. Offline tools still default to `data/cfor_reviews.db`. Keep the
shared file, its adjacent `.users` directory and its `.workspaces.db` map
together. See [investigation migration](../docs/workspace-migration.md).
