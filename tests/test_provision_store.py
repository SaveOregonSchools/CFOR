"""Only synthetic, isolated ownership and review databases are used here."""

import os
import sqlite3
import stat
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from uuid import uuid4

import pytest

from cfor import migrate, provision_store
from cfor.provision_store import provision_once, seed, verify
from cfor.workspaces import WorkspaceError, map_path, personal_path, users_dir, workspace_file


def _sql(path, sql):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(sql)


def _active():
    return True


@pytest.fixture
def store(tmp_path):
    base = tmp_path / "reviews" / "shared.db"
    history = tmp_path / "ledger" / "history.db"
    history.parent.mkdir(mode=0o700)
    migrate.initialize(base)
    return base, history


def test_seed_is_explicit_once_private_and_bound_to_the_paths(store, tmp_path):
    base, history = store
    for bad in (tmp_path / "missing" / "ledger.db", base.parent / "history.db",
                users_dir(base) / "history.db"):
        with pytest.raises(WorkspaceError):
            seed(base, bad)
        assert not bad.exists()
    with pytest.raises(WorkspaceError):
        provision_once(base, history, str(uuid4()), _active)
    assert not history.exists()
    seed(base, history)
    if os.name == "posix":
        assert stat.S_IMODE(history.stat().st_mode) == 0o600
    with pytest.raises(WorkspaceError):
        seed(base, history)
    other = tmp_path / "other" / "shared.db"
    migrate.initialize(other)
    with pytest.raises(WorkspaceError):
        verify(other, history)
    moved = history.rename(history.with_name("wrong.db"))
    with pytest.raises(WorkspaceError):
        verify(base, moved)


def test_preserve_all_historical_bindings_and_reject_sealed(store):
    base, history = store
    old, sealed = str(uuid4()), str(uuid4())
    migrate.provision(base, old)
    closed = migrate.provision(base, sealed)
    _sql(map_path(base), f"UPDATE bindings SET legacy_id=7, sealed=1 WHERE uuid='{sealed}'")
    _sql(closed, "INSERT INTO investigations VALUES ('1','A','keep','open','1','2')")
    before = closed.read_bytes()
    rows = set(migrate.audit(base))
    seed(base, history)
    with pytest.raises(WorkspaceError):
        provision_once(base, history, sealed, _active)
    provision_once(base, history, old, _active)
    assert set(migrate.audit(base)) == rows
    uid = str(uuid4())
    provision_once(base, history, uid, _active)
    path = personal_path(base, uid)
    assert set(migrate.audit(base)) == rows | {(uid, path.stem, None, 0)}
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(*) FROM investigations").fetchone() == (0,)
    _sql(path, "INSERT INTO investigations VALUES ('1','B','keep','open','1','2')")
    new = path.read_bytes()
    provision_once(base, history, uid, _active)
    assert path.read_bytes() == new and closed.read_bytes() == before
    assert personal_path(base, uid) == path
    verify(base, history)
    _sql(map_path(base), "UPDATE bindings SET sealed=0 WHERE sealed=1")
    with pytest.raises(WorkspaceError):
        provision_once(base, history, sealed, _active)


@pytest.mark.parametrize("problem", [
    "history", "map", "shared", "users", "missing_file", "missing_row", "lost_pair",
    "lost_ledger_row", "lost_both", "orphan", "orphan_journal", "empty_file",
    "legacy_id", "ledger_version", "map_version", "wal_map", "wal_ledger", "unrecorded",
    "changed_schema", "unexpected_trigger",
])
def test_incomplete_or_inconsistent_store_never_recreates_data(store, problem, tmp_path):
    base, history = store
    uid = str(uuid4())
    original = migrate.provision(base, uid)
    seed(base, history)
    if problem == "history":
        history.unlink()
    elif problem == "map":
        map_path(base).unlink()
    elif problem == "shared":
        base.unlink()
    elif problem == "users":
        users_dir(base).rename(tmp_path / "moved")
    elif problem in ("missing_file", "lost_pair", "lost_both"):
        original.unlink()
    elif problem == "orphan":
        workspace_file(base, "e" * 48).write_bytes(original.read_bytes())
    elif problem == "orphan_journal":
        (users_dir(base) / "unexpected.db-journal").touch()
    elif problem == "empty_file":
        original.write_bytes(b"")
    elif problem == "legacy_id":
        _sql(map_path(base), "UPDATE bindings SET legacy_id=123")
    elif problem in ("ledger_version", "map_version"):
        _sql(history if problem == "ledger_version" else map_path(base), "PRAGMA user_version=2")
    elif problem in ("wal_map", "wal_ledger"):
        _sql(history if problem == "wal_ledger" else map_path(base), "PRAGMA journal_mode=WAL")
    elif problem == "unrecorded":
        migrate.provision(base, str(uuid4()))
    elif problem == "changed_schema":
        _sql(history, "ALTER TABLE bindings RENAME COLUMN legacy_id TO old")
    elif problem == "unexpected_trigger":
        _sql(map_path(base), """CREATE TRIGGER damage AFTER INSERT ON bindings
              BEGIN DELETE FROM bindings; END""")
    if problem in ("missing_row", "lost_pair", "lost_both"):
        _sql(map_path(base), "DELETE FROM bindings")
    if problem in ("lost_ledger_row", "lost_both"):
        _sql(history, "DELETE FROM bindings")
    before = {p: p.read_bytes() for p in tmp_path.rglob("*.db")}
    with pytest.raises(WorkspaceError):
        verify(base, history)
    for candidate in (uid, str(uuid4())):
        with pytest.raises(WorkspaceError):
            provision_once(base, history, candidate, _active)
    assert {p: p.read_bytes() for p in tmp_path.rglob("*.db")} == before


@pytest.mark.parametrize("answers", [(False,), (1,), (True, False), (True, None), (True,)])
def test_recheck_failure_leaves_no_owner_or_file(store, answers):
    base, history = store
    uid = str(uuid4())
    seed(base, history)
    checks = iter(answers)
    calls = []

    def active():
        calls.append(len(list(users_dir(base).iterdir())))
        return next(checks)

    with pytest.raises(WorkspaceError):
        provision_once(base, history, uid, active)
    assert calls == ([0, 1] if answers[0] is True else [0])
    assert migrate.audit(base) == []
    verify(base, history)
    provision_once(base, history, uid, _active)
    with pytest.raises(WorkspaceError):
        provision_once(base, history, uid, lambda: False)


@pytest.mark.parametrize("uid", ["not-a-uuid", "00000000-0000-0000-0000-000000000000", None])
def test_invalid_uid_is_not_provisioned(store, uid):
    base, history = store
    seed(base, history)
    with pytest.raises(WorkspaceError):
        provision_once(base, history, uid, _active)
    assert migrate.audit(base) == []


def test_key_collision_never_deletes_a_preexisting_file(store, monkeypatch):
    base, history = store
    original = migrate.provision(base, str(uuid4()))
    before = original.read_bytes()
    seed(base, history)
    monkeypatch.setattr(provision_store.secrets, "token_hex", lambda size: original.stem)
    with pytest.raises(WorkspaceError):
        provision_once(base, history, str(uuid4()), _active)
    assert original.read_bytes() == before
    verify(base, history)


@pytest.mark.parametrize("authorized", [True, False])
def test_recheck_never_publishes_or_deletes_replaced_file(store, tmp_path, authorized):
    base, history = store
    seed(base, history)

    def active():
        path = next(users_dir(base).iterdir(), None)
        if path is None:
            return True
        path.rename(tmp_path / "aside.db")
        path.write_bytes(b"replacement")
        return authorized

    with pytest.raises(WorkspaceError):
        provision_once(base, history, str(uuid4()), active)
    with closing(sqlite3.connect(map_path(base))) as db:
        assert db.execute("SELECT count(*) FROM bindings").fetchone() == (0,)
    assert next(users_dir(base).iterdir()).read_bytes() == b"replacement"
    with pytest.raises(WorkspaceError):
        provision_once(base, history, str(uuid4()), _active)


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
def test_online_writers_keep_their_files_and_transactions(store, journal):
    base, history = store
    writer = migrate.provision(base, str(uuid4()))
    seed(base, history)
    with closing(sqlite3.connect(writer)) as db, db:
        db.execute(f"PRAGMA journal_mode={journal}")
        db.execute("INSERT INTO investigations VALUES ('1','A','keep','open','1','2')")
        provision_once(base, history, str(uuid4()), _active)
        assert db.in_transaction
    verify(base, history)


def test_concurrent_retries_create_exactly_one_file_per_owner(store):
    base, history = store
    seed(base, history)
    owners = [str(uuid4()), str(uuid4())] * 4
    barrier = Barrier(len(owners))

    def run(uid):
        barrier.wait(timeout=15)
        provision_once(base, history, uid, _active)

    with ThreadPoolExecutor(max_workers=len(owners)) as pool:
        list(pool.map(run, owners))
    assert {r[0] for r in migrate.audit(base)} == set(owners)
    assert len(list(users_dir(base).iterdir())) == 2
    verify(base, history)
