"""All inputs, including the shared legacy accounts store, are synthetic."""
import json
import os
import sqlite3
from contextlib import closing
from uuid import uuid4

import pytest

from cfor import migrate
from cfor.workspaces import (
    WorkspaceError,
    binding_path,
    map_path,
    personal_path,
    require_database,
    users_dir,
    workspace_file,
)


def _execute(path, sql):
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(sql)


def _bytes(root):
    return {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}


@pytest.fixture
def legacy(tmp_path):
    base = tmp_path / "shared.db"
    accounts = tmp_path / "snapshot.sqlite3"
    _execute(accounts, """
        PRAGMA user_version=1;
        CREATE TABLE identities(id,username,temporary,password_hash);
        CREATE TABLE memberships(app,account,role,enabled);
        CREATE TABLE sessions(digest);
        INSERT INTO sessions VALUES ('private-session');
        CREATE TABLE cfor_review_keys(account,workspace);
        INSERT INTO identities VALUES
            (1,'old-owner',0,'private-hash'),(2,'past-admin',0,'private-hash'),
            (3,'disabled',0,''),(4,'temporary',1,''),(5,'unrelated',0,''),
            (6,'no-grant',0,'');
        INSERT INTO memberships VALUES
            ('cfor',1,'User',1),('cfor',2,'Admin',1),('cfor',3,'User',0),('cfor',4,'User',1),
            ('irs990',1,'Admin',1),('irs990',5,'Admin',1);
    """)
    migrate.initialize_standalone(base)
    users_dir(base).mkdir(mode=0o700)
    for uid in (1, 3, 6):
        key = str(uid) * 48
        _execute(accounts, f"INSERT INTO cfor_review_keys VALUES ({uid}, '{key}')")
        path = workspace_file(base, key)
        migrate._create_reviews(path)
        _execute(path, f"""
            INSERT INTO investigations VALUES ('key', 'Case {uid}', 'history', 'open', 'start', 'finish');
            INSERT INTO finding_reviews
                (finding_id, source_module, pattern_type, investigation_name, notes, review_label,
                 excluded, exclusion_reason, ai_summary, ai_model, ai_generated_at, finding_json,
                 created_at, updated_at)
            VALUES ('fid','demo','type','Case {uid}','private notes','explained',1,'cause','brief',
                    'model','time','{{"transaction_ids":"1,2,3"}}','start','finish');
        """)
    plan = migrate.inventory(base, accounts)
    for row in plan["identities"]:
        if not row["temporary"]:
            row.update(uuid=str(uuid4()), verified=True, approve=row["enabled"],
                       create=row["workspace"] is None)
    return base, accounts, plan


def test_preserve_all_source_files_and_historical_investigations(legacy, tmp_path):
    base, accounts, plan = legacy
    before = _bytes(tmp_path)
    assert [r["legacy_id"] for r in plan["identities"]] == [1, 2, 3, 4, 6]
    assert plan["identities"][0]["role"] == "User"
    assert "unrelated" not in str(plan)
    assert "private-" not in str(plan)
    migrate.check(base, accounts, plan)
    assert _bytes(tmp_path) == before
    migrate.apply(base, accounts, plan)
    migrate.validate(base, accounts, plan)
    assert all(path.read_bytes() == data for path, data in before.items())
    mapping = map_path(base).read_bytes()
    assert b"private-" not in mapping and b"old-owner" not in mapping
    # No accounts database is available to the running application.
    accounts.rename(tmp_path / "offline.sqlite3")
    member, admin, disabled, _, absent = plan["identities"]
    first = personal_path(base, member["uuid"])
    assert first == workspace_file(base, "1" * 48)
    with closing(sqlite3.connect(first)) as db:
        assert db.execute("SELECT notes, ai_summary, excluded, review_label FROM finding_reviews").fetchone() == (
            "private notes", "brief", 1, "explained"
        )
    assert personal_path(base, admin["uuid"]) != first
    for uid in (absent["uuid"], disabled["uuid"], str(uuid4())):
        with pytest.raises(WorkspaceError):
            personal_path(base, uid)
    with pytest.raises(WorkspaceError):
        migrate.provision(base, disabled["uuid"])


@pytest.mark.parametrize("mistake", [
    "missing", "unverified", "username", "duplicate_uuid", "duplicate_row", "bad_key",
    "replacement", "implicit_creation", "other_source", "grant_disabled", "grant_temporary",
    "grant_missing", "role", "changed_legacy", "non_bool", "empty_uuid", "swapped", "shared",
])
def test_plan_conflicts_stop_before_any_write(legacy, mistake, tmp_path):
    base, accounts, plan = legacy
    member, admin, disabled, temp, absent = plan["identities"]
    if mistake == "missing":
        plan["identities"].pop()
    elif mistake == "unverified":
        member.update(verified=False)
    elif mistake == "username":
        member.update(uuid=member["username"])
    elif mistake == "duplicate_uuid":
        member.update(uuid=admin["uuid"])
    elif mistake == "duplicate_row":
        plan["identities"][0] = admin
    elif mistake == "bad_key":
        member.update(workspace=disabled["workspace"])
    elif mistake == "replacement":
        member.update(create=True)
    elif mistake == "implicit_creation":
        admin.update(create=False)
    elif mistake == "other_source":
        plan.update(source="other")
    elif mistake == "grant_disabled":
        disabled.update(approve=True)
    elif mistake == "grant_temporary":
        temp.update(uuid=str(uuid4()), verified=True, approve=True, create=True)
    elif mistake == "grant_missing":
        absent.update(approve=True)
    elif mistake == "role":
        member.update(role="Admin")
    elif mistake == "changed_legacy":
        _execute(accounts, "UPDATE memberships SET enabled=0 WHERE account=1")
    elif mistake == "non_bool":
        member.update(approve=1)
    elif mistake == "empty_uuid":
        member.update(uuid=None)
    elif mistake == "swapped":
        workspace_file(base, "1" * 48).write_bytes(base.read_bytes())
    elif mistake == "shared":
        _execute(base, "CREATE TABLE changed(id)")
    before = _bytes(tmp_path)
    with pytest.raises(WorkspaceError):
        migrate.apply(base, accounts, plan)
    assert _bytes(tmp_path) == before


@pytest.mark.parametrize("fault", [
    "missing_file", "orphan_file", "empty_file", "orphan_id", "duplicate_id", "duplicate_key",
    "unsafe_key", "journal", "broken_shared", "hardlink",
])
def test_inconsistent_sources_fail_closed(legacy, fault, tmp_path, monkeypatch):
    base, accounts, _ = legacy
    first = workspace_file(base, "1" * 48)
    if fault == "missing_file":
        first.rename(tmp_path / "elsewhere.db")
    elif fault == "orphan_file":
        workspace_file(base, "0" * 48).write_bytes(first.read_bytes())
    elif fault == "empty_file":
        first.write_bytes(b"")
    elif fault == "orphan_id":
        _execute(accounts, "DELETE FROM identities WHERE id=1")
    elif fault == "duplicate_id":
        _execute(accounts, "INSERT INTO cfor_review_keys SELECT * FROM cfor_review_keys WHERE account=1")
    elif fault == "duplicate_key":
        _execute(accounts, "INSERT INTO cfor_review_keys SELECT 2,workspace FROM cfor_review_keys WHERE account=1")
    elif fault == "unsafe_key":
        _execute(accounts, "UPDATE cfor_review_keys SET workspace='../shared' WHERE account=1")
    elif fault == "journal":
        (tmp_path / "snapshot.sqlite3-wal").touch()
    elif fault == "broken_shared":
        _execute(base, "DROP TABLE investigations")
    elif fault == "hardlink":
        try:
            os.link(first, tmp_path / "alias.db")
        except PermissionError:
            # Some Windows sandboxes deny link creation even in a test directory.
            from pathlib import Path
            from types import SimpleNamespace
            original = Path.lstat
            linked = SimpleNamespace(st_mode=first.stat().st_mode, st_nlink=2)
            monkeypatch.setattr(Path, "lstat", lambda path: linked if path == first else original(path))
    before = _bytes(tmp_path)
    with pytest.raises(WorkspaceError):
        migrate.inventory(base, accounts)
    assert _bytes(tmp_path) == before


def test_audit_matches_plan_and_never_replaces_maps(legacy, tmp_path):
    base, accounts, plan = legacy
    migrate.apply(base, accounts, plan)
    before = _bytes(tmp_path)
    with pytest.raises(WorkspaceError, match="already exists"):
        migrate.apply(base, accounts, plan)
    assert _bytes(tmp_path) == before
    _execute(map_path(base), "UPDATE bindings SET sealed=0 WHERE legacy_id=3")
    with pytest.raises(WorkspaceError):
        migrate.validate(base, accounts, plan)


def test_reconcile_only_the_original_sealed_association(legacy):
    base, accounts, plan = legacy
    migrate.apply(base, accounts, plan)
    uid = plan["identities"][2]["uuid"]
    with pytest.raises(WorkspaceError):
        migrate.confirm(base, uid, 1)
    with pytest.raises(WorkspaceError):
        migrate.confirm(base, str(uuid4()), 3)
    with pytest.raises(WorkspaceError):
        personal_path(base, uid)
    migrate.main(["confirm", "--reviews", str(base), "--uuid", uid, "--legacy-id", "3"])
    assert personal_path(base, uid) == workspace_file(base, "3" * 48)
    with pytest.raises(WorkspaceError):
        migrate.confirm(base, uid, 3)


def test_provisioning_no_recreation(tmp_path):
    base = tmp_path / "new.db"
    migrate.initialize(base)
    uid = str(uuid4())
    path = migrate.provision(base, uid)
    assert personal_path(base, uid) == path
    with pytest.raises(WorkspaceError):
        migrate.provision(base, uid)
    path.rename(tmp_path / "saved.db")
    with pytest.raises(WorkspaceError):
        personal_path(base, uid)
    with pytest.raises(WorkspaceError):
        migrate.provision(base, str(uuid4()))
    assert not path.exists()
    with pytest.raises(WorkspaceError):
        migrate.initialize_standalone(base)
    with pytest.raises(WorkspaceError):
        migrate.initialize_standalone(path)


def test_standalone_requires_marker_even_for_copies_outside_protected_set(tmp_path):
    local = tmp_path / "local.db"
    migrate.initialize_standalone(local)
    require_database(local, standalone=True)
    protected = tmp_path / "shared.db"
    migrate.initialize(protected)
    personal = migrate.provision(protected, str(uuid4()))
    for source in (protected, personal):
        duplicate = tmp_path / source.name.replace(".db", "-copy.db")
        duplicate.write_bytes(source.read_bytes())
        require_database(duplicate)
        with pytest.raises(WorkspaceError, match="standalone"):
            require_database(duplicate, standalone=True)
    users_dir(local).mkdir()
    with pytest.raises(WorkspaceError):
        require_database(local, standalone=True)
    users_dir(local).rename(tmp_path / "retired")
    map_path(local).touch()
    with pytest.raises(WorkspaceError):
        require_database(local, standalone=True)


def test_recheck_binding_during_exclusive_write(tmp_path):
    base = tmp_path / "shared.db"
    migrate.initialize(base)
    uid = str(uuid4())
    path = migrate.provision(base, uid)
    with closing(sqlite3.connect(path)) as writer:
        writer.execute("BEGIN EXCLUSIVE")
        assert binding_path(base, uid) == path
        _execute(map_path(base), "UPDATE bindings SET sealed=1")
        with pytest.raises(WorkspaceError):
            binding_path(base, uid)
        writer.rollback()


def test_cli_shared_only_and_duplicate_json_key(tmp_path, capsys, monkeypatch):
    tmp_path.chmod(0o700)
    base = tmp_path / "shared.db"
    accounts = tmp_path / "snapshot.sqlite3"
    plan = tmp_path / "private.migration.json"
    args = ["--reviews", str(base)]
    migrate.main(["init-standalone", *args])
    require_database(base)
    assert not map_path(base).exists()
    _execute(accounts, """
        PRAGMA user_version=1;
        CREATE TABLE identities(id,username,temporary,password_hash);
        CREATE TABLE memberships(app,account,role,enabled);
        INSERT INTO identities VALUES (1,'private-name',0,'secret-hash');
        INSERT INTO memberships VALUES ('cfor',1,'Admin',1);
    """)
    flags = [*args, "--accounts", str(accounts), "--plan", str(plan)]
    if migrate._in_checkout(plan):  # pytest --basetemp may be in the checkout
        with pytest.raises(SystemExit):
            migrate.main(["inventory", *flags])
        monkeypatch.setattr(migrate, "_in_checkout", lambda _: False)
    migrate.main(["inventory", *flags])
    parsed = json.loads(plan.read_text(encoding="utf-8"))
    uid = str(uuid4())
    parsed["identities"][0].update(uuid=uid, verified=True, approve=True, create=True)
    text = json.dumps(parsed)
    plan.write_text(text.replace('"approve": true', '"approve": false, "approve": true'), encoding="utf-8")
    with pytest.raises(SystemExit):
        migrate.main(["check", *flags])
    plan.write_text(text, encoding="utf-8")
    migrate.main(["check", *flags])
    assert not map_path(base).exists() and not users_dir(base).exists()
    migrate.main(["apply", *flags])
    migrate.main(["validate", *flags])
    migrate.main(["audit", *args])
    with pytest.raises(WorkspaceError):
        require_database(base, standalone=True)
    assert personal_path(base, uid).is_file()
    output = str(capsys.readouterr())
    assert "private-name" not in output and uid not in output
