"""Offline workspace setup and legacy migration. Requires a write freeze and backups."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path

from .workspaces import (
    STANDALONE_ID,
    WorkspaceError,
    check_closed,
    check_path,
    check_unbound,
    check_uuid,
    map_path,
    readonly,
    require_database,
    users_dir,
    workspace_file,
)


def _exclusive(path: Path) -> int:
    check_closed(path)
    return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)


def _connect(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.absolute().as_uri() + "?mode=rw", uri=True)


def _create_reviews(path: Path, *, standalone=False) -> None:
    from .review_store import _initialize

    os.close(_exclusive(path))
    with closing(_connect(path)) as db:
        _initialize(db)
        if standalone:
            db.execute(f"PRAGMA application_id={STANDALONE_ID}")
    require_database(path, offline=True, standalone=standalone)


def _new_map(base: Path, bindings: list) -> None:
    path = map_path(base)
    os.close(_exclusive(path))
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""
            CREATE TABLE bindings (
                uuid TEXT PRIMARY KEY NOT NULL,
                workspace TEXT UNIQUE NOT NULL,
                legacy_id INTEGER UNIQUE,
                sealed INTEGER NOT NULL CHECK (sealed IN (0, 1))
            )
        """)
        db.executemany("INSERT INTO bindings VALUES (?,?,?,?)", bindings)
        db.execute("PRAGMA user_version=1")


def _not_personal(base: Path) -> None:
    if any(part.casefold().endswith(".users") for part in base.resolve().parts):
        raise WorkspaceError("Never use a personal workspace as the shared database.")


def _initialize_base(base: Path, *, standalone: bool) -> None:
    check_unbound(base)
    base.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    check_path(base.parent, directory=True)
    _create_reviews(base, standalone=standalone)


def initialize_standalone(base: Path) -> None:
    """Only create a dedicated standalone database, always under a fresh name."""
    _initialize_base(base, standalone=True)


def initialize(base: Path) -> None:
    _initialize_base(base, standalone=False)
    users_dir(base).mkdir(mode=0o700)
    _new_map(base, [])


def _files(base: Path, keys: list) -> None:
    """Compare the entire closed directory to the expected set, including sealed cases."""
    _not_personal(base)
    check_path(base.parent, directory=True)
    require_database(base, offline=True)
    expected = {workspace_file(base, key) for key in keys}
    if len(expected) != len(keys):
        raise WorkspaceError("Duplicate workspace key.")
    directory = users_dir(base)
    actual = set()
    if os.path.lexists(directory):
        check_path(directory, directory=True)
        actual = set(directory.iterdir())
    if {p.name for p in expected} != {p.name for p in actual}:
        raise WorkspaceError("Missing or orphaned personal workspace files. Reconcile the entire directory.")
    for path in expected:
        require_database(path, offline=True)


def audit(base: Path) -> list:
    with readonly(map_path(base), offline=True, private=True) as db:
        if db.execute("PRAGMA user_version").fetchone() != (1,):
            raise WorkspaceError("Unsupported workspace map.")
        rows = db.execute("SELECT uuid, workspace, legacy_id, sealed FROM bindings").fetchall()
    ids, legacy_ids = set(), set()
    for uid, _, legacy, sealed in rows:
        check_uuid(uid)
        if uid in ids or legacy in legacy_ids or sealed not in (0, 1):
            raise WorkspaceError("Duplicate or invalid binding.")
        ids.add(uid)
        if legacy is not None:
            legacy_ids.add(legacy)
    _files(base, [key for _, key, _, _ in rows])
    return rows


def _personal(base: Path) -> str:
    users_dir(base).mkdir(mode=0o700, exist_ok=True)
    check_path(users_dir(base), directory=True)
    key = secrets.token_hex(24)
    _create_reviews(workspace_file(base, key))
    return key


def provision(base: Path, user_id: str) -> Path:
    """For a confirmed new user only. Never fill in a missing historical file."""
    check_uuid(user_id)
    if any(uid == user_id for uid, *_ in audit(base)):
        raise WorkspaceError("UUID already recorded. Check the existing association.")
    with closing(_connect(map_path(base))) as db, db:
        db.execute("BEGIN IMMEDIATE")
        key = _personal(base)
        db.execute("INSERT INTO bindings VALUES (?,?,NULL,0)", (user_id, key))
    return workspace_file(base, key)


def confirm(base: Path, user_id: str, legacy_id: int) -> None:
    """Release a sealed association after independent verification. Cannot reassign it."""
    check_uuid(user_id)
    audit(base)
    with closing(_connect(map_path(base))) as db, db:
        result = db.execute(
            "UPDATE bindings SET sealed=0 WHERE sealed=1 AND uuid=? AND legacy_id=?",
            (user_id, legacy_id),
        )
        if result.rowcount != 1:
            raise WorkspaceError("No sealed workspace matches both IDs.")


def _review_digest(path: Path) -> str:
    check_path(path)
    digest = sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _source(base: Path, accounts: Path, *, applied=False) -> dict:
    """Read only CFOR-relevant identity, membership and workspace columns."""
    with readonly(accounts, offline=True) as db:
        if db.execute("PRAGMA user_version").fetchone() != (1,):
            raise WorkspaceError("Unrecognized legacy database version.")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"memberships", "identities"} <= tables:
            raise WorkspaceError("Missing legacy tables.")
        memberships = {}
        for account, role, enabled in db.execute(
                "SELECT account, role, enabled FROM memberships WHERE app='cfor'"):
            if account in memberships or role not in {"User", "Admin"} or enabled not in (0, 1):
                raise WorkspaceError("Duplicate or invalid CFOR membership.")
            memberships[account] = (role, bool(enabled))
        keys = {}
        if "cfor_review_keys" in tables:
            for account, key in db.execute("SELECT account, workspace FROM cfor_review_keys"):
                if account in keys:
                    raise WorkspaceError("Multiple workspaces mapped to one legacy identity.")
                workspace_file(base, key)
                keys[account] = key
        rows = []
        for account in sorted(memberships.keys() | keys.keys()):
            records = db.execute(
                "SELECT username, temporary FROM identities WHERE id=?", (account,)
            ).fetchall()
            if (type(account) is not int or len(records) != 1 or records[0][1] not in (0, 1)
                    or not isinstance(records[0][0], str)):
                raise WorkspaceError("Missing or ambiguous legacy identity.")
            role, enabled = memberships.get(account, (None, False))
            rows.append({
                "legacy_id": account, "username": records[0][0], "temporary": bool(records[0][1]),
                "role": role, "enabled": enabled, "workspace": keys.get(account),
            })
    # Validation of the published map already audited the full directory, including
    # any explicitly created files. Only the original review files are frozen.
    if not applied:
        _files(base, list(keys.values()))
    for row in rows:
        key = row["workspace"]
        row["workspace_sha256"] = _review_digest(workspace_file(base, key)) if key else None
    return {"source": str(accounts.resolve()), "reviews": str(base.resolve()),
            "reviews_sha256": _review_digest(base), "identities": rows}


def inventory(base: Path, accounts: Path) -> dict:
    plan = _source(base, accounts)
    for row in plan["identities"]:
        row.update(uuid=None, verified=False, approve=False, create=False)
    return plan


def _reviewed(base: Path, accounts: Path, plan: dict, *, applied=False) -> list:
    """Only four operator fields are editable. Require exact source, IDs, roles and keys."""
    source = _source(base, accounts, applied=applied)
    if (not isinstance(plan, dict) or set(plan) != set(source)
            or plan["source"] != source["source"] or plan["reviews"] != source["reviews"]
            or plan["reviews_sha256"] != source["reviews_sha256"]
            or not isinstance(plan["identities"], list)
            or len(plan["identities"]) != len(source["identities"])):
        raise WorkspaceError("Unexpected source, shared database change or incomplete plan.")
    seen, bindings = set(), []
    for row, original in zip(plan["identities"], source["identities"]):
        flags = {"verified", "approve", "create"}
        if (not isinstance(row, dict) or set(row) != set(original) | flags | {"uuid"}
                or any(type(row[k]) is not type(v) or row[k] != v for k, v in original.items())
                or any(type(row[k]) is not bool for k in flags)):
            raise WorkspaceError("Legacy records or workspaces changed, or the plan has invalid rows.")
        uid, key = row["uuid"], row["workspace"]
        if row["approve"] and (row["temporary"] or not row["enabled"]):
            raise WorkspaceError("Cannot approve a disabled, absent or temporary CFOR membership.")
        if row["create"] != (row["approve"] and key is None):
            raise WorkspaceError("Explicit creation is required only for approved members with no key.")
        if not row["verified"] or uid is None:
            if key or row["approve"] or row["verified"] or uid is not None:
                raise WorkspaceError("Every workspace and approved member requires a verified UUID.")
            continue
        check_uuid(uid)
        if uid in seen:
            raise WorkspaceError("Duplicate UserMgr UUID.")
        seen.add(uid)
        if key or row["create"]:
            bindings.append((uid, key, row["legacy_id"], int(not row["approve"])))
    return bindings


def check(base: Path, accounts: Path, plan: dict) -> list:
    if os.path.lexists(map_path(base)):
        raise WorkspaceError("A map already exists. Validate it instead of overwriting.")
    check_closed(map_path(base))
    return _reviewed(base, accounts, plan)


def validate(base: Path, accounts: Path, plan: dict) -> None:
    actual = {uid: (key, legacy, sealed) for uid, key, legacy, sealed in audit(base)}
    expected = _reviewed(base, accounts, plan, applied=True)
    if len(actual) != len(expected):
        raise WorkspaceError("Map size differs from the approved plan.")
    for uid, key, legacy, sealed in expected:
        if uid not in actual or actual[uid] != (key or actual[uid][0], legacy, sealed):
            raise WorkspaceError("Map differs from the approved plan.")


def apply(base: Path, accounts: Path, plan: dict) -> None:
    bindings = check(base, accounts, plan)
    _new_map(base, [(uid, key or _personal(base), legacy, sealed)
                    for uid, key, legacy, sealed in bindings])
    validate(base, accounts, plan)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise WorkspaceError("Duplicate JSON field.")
    return result


def _in_checkout(path: Path) -> bool:
    return any((directory / ".git").exists() for directory in path.resolve().parents)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action, help_text in {
        "init": "Create a fresh shared database and empty protected workspace map",
        "init-standalone": "Create a fresh, unrestricted personal installation",
        "audit": "Check all mapped files after cutover without the legacy database",
        "provision": "Create a personal workspace for a verified new owner",
        "confirm": "Release an existing sealed pair after independent approval",
        "inventory": "Write a new private plan for operator review",
        "check": "Dry run the reviewed migration without writing anything",
        "apply": "Write a new map and any explicitly approved new workspaces",
        "validate": "Verify the published map and frozen reviews before any edits",
    }.items():
        sub = commands.add_parser(action, help=help_text, description=help_text)
        sub.add_argument("--reviews", type=Path, required=True, help="Shared review database file")
        if action in ("inventory", "check", "apply", "validate"):
            sub.add_argument("--accounts", type=Path, required=True, help="Closed legacy snapshot")
            sub.add_argument("--plan", type=Path, required=True, help="Private *.migration.json")
        if action in ("provision", "confirm"):
            sub.add_argument("--uuid", required=True, help="Verified UserMgr UUID")
        if action == "confirm":
            sub.add_argument("--legacy-id", required=True, type=int, help="Existing sealed legacy ID")
    args = parser.parse_args(argv)
    base = args.reviews
    try:
        if args.action in ("init", "init-standalone"):
            (initialize if args.action == "init" else initialize_standalone)(base)
        elif args.action == "provision":
            provision(base, args.uuid)
        elif args.action == "confirm":
            confirm(base, args.uuid, args.legacy_id)
        elif args.action == "audit":
            print(f"Checked {len(audit(base))} bindings.")
        else:
            path = args.plan
            if (not path.name.endswith(".migration.json")
                    or _in_checkout(path)
                    or users_dir(base).resolve() in path.resolve().parents):
                raise WorkspaceError("Use a private *.migration.json file outside checkouts and .users.")
            check_path(path.parent, directory=True, private=True)
            if args.action == "inventory":
                plan = inventory(base, args.accounts)
                with os.fdopen(_exclusive(path), "w", encoding="utf-8") as output:
                    json.dump(plan, output, indent=2)
                print(f"Review {len(plan['identities'])} legacy identities privately.")
            else:
                check_path(path, private=True)
                plan = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
                {"check": check, "apply": apply, "validate": validate}[args.action](base, args.accounts, plan)
                print(f"Approved CFOR memberships: {sum(r['approve'] for r in plan['identities'])}.")
    except WorkspaceError as exc:
        parser.error(str(exc))
    except (OSError, sqlite3.Error, ValueError, TypeError, RecursionError, OverflowError):
        parser.error("Failed. Check private paths, plan format and SQLite snapshots before retrying.")
    print(f"{args.action} succeeded.")


if __name__ == "__main__":
    main()
