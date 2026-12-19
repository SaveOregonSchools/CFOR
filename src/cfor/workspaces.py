"""Read-only lookup of private CFOR workspaces. No legacy store or implicit enrollment."""

from __future__ import annotations

import os
import re
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import UUID

# Mark only fresh, explicitly unrestricted databases. A copy of a protected
# personal file must stay unusable in standalone even outside its .users path.
STANDALONE_ID = int.from_bytes(b"CFSL", "big")


class WorkspaceError(RuntimeError):
    """A workspace or its ownership cannot be verified."""


def map_path(base: Path) -> Path:
    return base.with_name(base.name + ".workspaces.db")


def users_dir(base: Path) -> Path:
    return base.with_name(base.name + ".users")


def check_uuid(value: str) -> None:
    try:
        uid = UUID(value) if isinstance(value, str) else None
        if uid is not None and uid.int and str(uid) == value:
            return
    except ValueError:
        pass
    raise WorkspaceError("Expected a canonical, nonzero UserMgr UUID.")


def workspace_file(base: Path, key: str) -> Path:
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{48}", key):
        raise WorkspaceError("Invalid workspace key.")
    return users_dir(base) / (key + ".db")


def check_path(path: Path, *, directory=False, private=False) -> None:
    try:
        info = path.lstat()
    except OSError:
        raise WorkspaceError("A required file or directory is unavailable.") from None
    ordinary = (stat.S_ISDIR(info.st_mode) if directory
                else stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    if not ordinary or (os.name == "nt" and info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise WorkspaceError("Expected an ordinary file or directory without links.")
    if os.name == "posix" and info.st_mode & (0o077 if private else 0o022):
        raise WorkspaceError("Check private file and directory permissions.")


def check_closed(path: Path) -> None:
    if any(os.path.lexists(str(path) + suffix) for suffix in ("-wal", "-shm", "-journal")):
        raise WorkspaceError("Use a consistent, closed SQLite snapshot without journal files.")


@contextmanager
def readonly(path: Path, *, offline=False, private=False):
    check_path(path, private=private)
    uri = path.absolute().as_uri() + "?mode=ro"
    if offline:
        check_closed(path)
        uri += "&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if offline and db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise WorkspaceError("SQLite consistency check failed.")
        yield db


def check_unbound(path: Path) -> None:
    """A shared file cannot double as a standalone or new installation."""
    resolved = path.resolve()
    if (path.absolute() != resolved
            or any(part.casefold().endswith(".users") for part in resolved.parts)
            or os.path.lexists(users_dir(path)) or os.path.lexists(map_path(path))):
        raise WorkspaceError("Use a separate workspace outside any existing review set.")
    check_closed(map_path(path))


def require_database(path: Path, *, offline=False, standalone=False) -> None:
    """Do not allow schema initialization to hide a missing or empty review file."""
    if standalone:
        check_unbound(path)
    try:
        with readonly(path, offline=offline) as db:
            if standalone and db.execute("PRAGMA application_id").fetchone() != (STANDALONE_ID,):
                raise WorkspaceError("This file was not initialized for standalone use.")
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"finding_reviews", "investigations"} <= tables:
                raise WorkspaceError("Missing review database tables.")
            db.execute("""
                SELECT finding_id, source_module, pattern_type, first_date, last_date,
                       committee_ids, transaction_ids, explanation, interest_score,
                       investigation_name, review_label, notes, excluded, exclusion_reason,
                       ai_summary, ai_model, ai_generated_at, finding_json, created_at, updated_at
                FROM finding_reviews LIMIT 0
            """)
            db.execute("""
                SELECT investigation_key, name, summary, status, created_at, updated_at
                FROM investigations LIMIT 0
            """)
    except sqlite3.Error:
        raise WorkspaceError("Invalid or unavailable review database.") from None


def binding_path(base: Path, user_id: str) -> Path:
    """Recheck ownership before commit without a second reader on a locked review file."""
    check_uuid(user_id)
    check_path(base.parent, directory=True)
    check_path(users_dir(base), directory=True)
    try:
        with readonly(map_path(base), private=True) as db:
            if db.execute("PRAGMA user_version").fetchone() != (1,):
                raise WorkspaceError("Unsupported workspace map.")
            rows = db.execute("""
                SELECT workspace, sealed FROM bindings WHERE uuid=?
            """, (user_id,)).fetchall()
            if (len(rows) != 1 or rows[0][1] != 0 or db.execute(
                    "SELECT count(*) FROM bindings WHERE workspace=?", (rows[0][0],)
            ).fetchone() != (1,)):
                raise WorkspaceError("No unique, verified workspace.")
    except sqlite3.Error:
        raise WorkspaceError("Workspace map unavailable.") from None
    path = workspace_file(base, rows[0][0])
    check_path(path)
    return path


def personal_path(base: Path, user_id: str) -> Path:
    """Resolve the binding and check the review schema before entering a workspace."""
    path = binding_path(base, user_id)
    require_database(path)
    return path
