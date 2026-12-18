"""Use disposable stores only. No installed IRS app or live accounts are required."""
from pathlib import Path
import os
import secrets
import sqlite3
import sys
from types import SimpleNamespace

import pytest

from cfor import access
from cfor.access import __main__ as cli
from cfor.access.store import AccountError, Store, Throttled


@pytest.fixture
def private(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setenv("CFOR_AUTH_DIR", str(tmp_path / "accounts"))
    monkeypatch.setenv("IRS_AUTH_DIR", str(tmp_path / "irs"))
    monkeypatch.setenv("OR_CF_DB_PATH", str(tmp_path / "data" / "campaign.db"))
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(tmp_path / "reviews" / "notes.db"))
    return access.configured_store()


def _terminal(monkeypatch, *answers):
    stream = iter(answers)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: next(stream))


def test_default_store_never_inherits_irs_configuration(private, tmp_path, monkeypatch):
    monkeypatch.delenv("CFOR_AUTH_DIR")
    local = access.configured_store()
    assert local.path == tmp_path / ".local" / "share" / "cfor" / "access" / "accounts.sqlite3"
    assert local.app == "cfor"
    assert not access.is_configured(local)
    assert not local.path.parent.exists()
    from_env_file = tmp_path / "custom"
    (tmp_path / ".env").write_text(f"CFOR_AUTH_DIR={from_env_file.as_posix()}\n", encoding="utf8")
    cli.main(["status"])
    assert access.configured_store().path.parent == from_env_file
    assert not from_env_file.exists()
    assert not (tmp_path / "irs").exists()


def test_forbid_code_and_data_directories(private, tmp_path):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / ".git").touch()  # A worktree can use a file instead of a directory.
    for path in ("relative", access.PROJECT_ROOT / "src/cfor/static", tmp_path / "data",
                 tmp_path / "reviews" / "nested", checkout / "ignored", __file__):
        with pytest.raises(AccountError):
            access.configured_store(path)
    assert not private.path.exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX modes and symlinks")
def test_reject_public_directory_and_resolved_data_path(private, tmp_path):
    (tmp_path / "data").mkdir()
    link = tmp_path / "other"
    link.symlink_to(tmp_path / "data", target_is_directory=True)
    with pytest.raises(AccountError):
        access.configured_store(link)
    private.path.parent.mkdir()
    private.path.parent.chmod(0o755)
    with pytest.raises(AccountError, match="private"):
        private.initialize("owner", secrets.token_urlsafe())
    assert not private.path.exists()


def test_cli_rejects_password_arguments_and_insecure_input(private, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: False))
    with pytest.raises(SystemExit):
        cli.main(["init", "owner"])
    assert "terminal" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli.main(["init", "owner", "extra"])
    with pytest.raises(SystemExit):
        cli.main(["--app", "irs990", "init", "owner"])
    _terminal(monkeypatch, "short", "short", "mismatch", "other")
    with pytest.raises(SystemExit):
        cli.main(["init", "owner"])
    assert "passphrase between" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli.main(["init", "owner"])
    assert "did not match" in capsys.readouterr().err
    assert not private.path.exists()


def test_isolated_credentials_with_the_same_login(private, tmp_path, monkeypatch, capsys):
    other = Store(tmp_path / "irs", "irs990")
    password, sibling_password = secrets.token_urlsafe(), secrets.token_urlsafe()
    other.initialize("case.owner", sibling_password)
    _terminal(monkeypatch, password, password)
    cli.main(["init", "Case.Owner"])
    assert access.is_configured(private)
    with pytest.raises(SystemExit):
        cli.main(["init", "someone"])
    cli.main(["status"])
    output = capsys.readouterr()
    assert "CFOR-only" in output.out
    assert "case.owner" not in output.out.lower() and password not in output.out + output.err
    assert other.login("case.owner", password, "host") is None
    assert private.login("case.owner", sibling_password, "host") is None
    actor = private.resolve(private.login("case.owner", password, "host"))
    assert actor.admin
    for action in ("disable", "role", "reset"):
        with pytest.raises(AccountError, match="at least one"):
            private.manage(actor, action, "case.owner", "User", secrets.token_urlsafe())
    assert private.resolve(private.login("case.owner", password, "host")).admin


def test_explicit_grants_share_password_but_not_privileges(private, tmp_path, monkeypatch, capsys):
    irs = Store(private.path.parent, "irs990")
    owner, temporary, permanent, changed = (secrets.token_urlsafe() for _ in range(4))
    irs.initialize("director", owner)
    irs_actor = irs.resolve(irs.login("director", owner, "a"))
    irs.manage(irs_actor, "create", "colleague", "Admin", temporary)
    assert not access.is_configured(private)
    assert private.login("director", owner, "b") is None
    with pytest.raises(SystemExit):
        cli.main(["grant", "director", "User"])
    assert "Admin first" in capsys.readouterr().err
    cli.main(["grant", "director", "Admin"])
    assert access.is_configured(private)
    with pytest.raises(SystemExit):
        cli.main(["grant", "colleague", "User"])
    assert "password setup" in capsys.readouterr().err
    irs.change_password(irs.resolve(irs.login("colleague", temporary, "a")), temporary, permanent)
    cli.main(["grant", "colleague", "User"])
    cli.main(["status"])
    printed = capsys.readouterr().out
    assert "Shared" in printed and "director" not in printed.split() and "colleague" not in printed
    cfor_actor = private.resolve(private.login("director", owner, "b"))
    assert all(row["shared"] for row in private.accounts(cfor_actor))
    private.manage(cfor_actor, "create", "cfor.only", "User", secrets.token_urlsafe())
    assert {r["username"] for r in irs.accounts(irs_actor)} == {"director", "colleague"}
    cfor_sid = private.login("colleague", permanent, "b")
    irs_sid = irs.login("colleague", permanent, "a")
    assert irs.resolve(irs_sid).admin and not private.resolve(cfor_sid).admin
    assert irs.resolve(cfor_sid) is None and private.resolve(irs_sid) is None
    with pytest.raises(AccountError, match="shared"):
        private.manage(cfor_actor, "reset", "colleague", password=changed)
    private.manage(cfor_actor, "disable", "colleague")
    assert private.resolve(cfor_sid) is None and irs.resolve(irs_sid).admin
    private.manage(cfor_actor, "enable", "colleague")
    assert private.resolve(cfor_sid) is None
    cfor_sid = private.login("colleague", permanent, "b")
    _terminal(monkeypatch, changed, changed)
    cli.main(["recover", "colleague"])
    assert private.resolve(cfor_sid) is None and irs.resolve(irs_sid) is None
    assert irs.resolve(irs.login("colleague", changed, "a")).admin
    assert private.resolve(private.login("colleague", changed, "b")).role == "User"


def test_cli_snapshots_omit_sessions_and_attempts(private, tmp_path, monkeypatch):
    password = secrets.token_urlsafe()
    private.initialize("owner", password)
    sibling = Store(private.path.parent, "irs990")
    sibling.grant("owner", "Admin")
    sid = private.login("owner", password, "office")
    assert private.login("owner", "wrong", "office") is None
    backup = tmp_path / "backup"
    cli.main(["backup", str(backup)])
    assert private.resolve(sid).admin
    with pytest.raises(SystemExit):
        cli.main(["backup", str(backup)])
    with pytest.raises(SystemExit):
        cli.main(["restore", str(backup)])
    monkeypatch.setenv("CFOR_AUTH_DIR", str(tmp_path / "restored"))
    cli.main(["restore", str(backup)])
    restored = access.configured_store()
    assert access.is_configured(restored)
    assert restored.resolve(sid) is None
    with restored.connect() as db:
        assert db.execute("SELECT count(*) FROM attempts").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM memberships").fetchone()[0] == 2
        assert db.execute("SELECT password_hash FROM identities").fetchone()[0].startswith("scrypt:")
    assert restored.resolve(restored.login("owner", password, "office")).admin


def test_reject_incompatible_schema_without_modifying_it(private):
    private.path.parent.mkdir(mode=0o700)
    private.path.touch(mode=0o600)
    with sqlite3.connect(private.path) as db:
        db.execute("PRAGMA user_version=99")
    with pytest.raises(AccountError, match="Unsupported"):
        access.is_configured(private)
    with pytest.raises(SystemExit):
        cli.main(["status"])


def test_failed_sign_ins_are_throttled_across_apps(private, monkeypatch):
    # Avoid paying for six expensive hashes in a test of just the rate counter.
    private.initialize("owner", secrets.token_urlsafe())
    irs = Store(private.path.parent, "irs990")
    monkeypatch.setattr(access.store, "check_password_hash", lambda *args: False)
    for _ in range(6):
        assert irs.login("Owner", "wrong", "office") is None
    with pytest.raises(Throttled):
        private.login("owner", "wrong", "home")
