# Contributing

Bug reports and pull requests are welcome. Please keep changes focused and avoid committing campaign finance source files, SQLite databases, query exports, or other large generated artifacts.

## Local checks

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest
```

By contributing, you agree that your contribution is licensed under the repository's GNU Affero General Public License v3.0.
