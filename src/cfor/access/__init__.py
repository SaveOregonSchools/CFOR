"""CFOR configuration for local or explicitly shared account storage.

store.py is vendored unchanged from SaveOregonSchools/irs990-tool,
access/store.py at b1c8047095e0786bb0a3bb941ddac23c06ea67d4 (AGPL-3.0-only).
Keep the store protocol compatible with other applications using this directory.
"""
import os
from pathlib import Path

from .store import AccountError, Store


APP_ID = "cfor"
PROJECT_ROOT = Path(__file__).resolve().parents[3]


def configured_store(directory=None):
    """Only CFOR_AUTH_DIR selects a different directory for a running app."""
    if directory is None:
        directory = os.getenv("CFOR_AUTH_DIR") or Path.home() / ".local" / "share" / APP_ID / "access"
    path = Path(directory).expanduser()
    if not path.is_absolute() or path.is_file():
        raise AccountError("Enter the absolute path of the account directory.")
    store = Store(path, APP_ID)
    blocked = [PROJECT_ROOT, Path("/opt/cfor-releases").resolve()]
    for key in ("OR_CF_DB_PATH", "CFOR_REVIEWS_DB_PATH"):
        raw = os.getenv(key)
        if raw:
            blocked.append(Path(raw).expanduser().resolve().parent)
    if any(store.path.is_relative_to(root) for root in blocked) or any(
            (parent / ".git").exists() for parent in store.path.parents):
        raise AccountError("Keep accounts outside code, release, research and review directories.")
    return store


def is_configured(store):
    """Check enrollment without creating a database or exposing user details."""
    if not store.path.exists():
        return False
    with store.connect() as db:
        return db.execute("""
            SELECT 1 FROM memberships m JOIN identities i ON i.id=m.account
            WHERE m.app=? AND m.enabled AND m.role='Admin' AND NOT i.temporary
            LIMIT 1
        """, (store.app,)).fetchone() is not None
