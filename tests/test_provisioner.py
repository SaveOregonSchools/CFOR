"""Exercise the private helper with real kernel socket credentials."""

import json
import os
import secrets
import socket
import sys
from uuid import uuid4

import pytest

from cfor import provision_store, provisioner
from cfor.migrate import audit, initialize

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux socket helper")


@pytest.fixture
def installation(tmp_path):
    pytest.importorskip("usermgr_client")
    base = tmp_path / "reviews" / "shared.db"
    initialize(base)
    history = tmp_path / "protected" / "history.db"
    history.parent.mkdir(mode=0o700)
    args = ["--reviews", str(base), "--history", str(history)]
    provisioner.main(["seed", *args])
    provisioner.main(["verify", *args])
    with pytest.raises(SystemExit):
        provisioner.main(["seed", *args])
    return base, history


class Checker:
    def __init__(self):
        self.grant = dict(user_id=str(uuid4()), session_id=secrets.token_urlsafe(32),
                          app_id="cfor", role="User")
        self.calls = 0

    def is_active(self, identity):
        self.calls += 1
        return all(getattr(identity, k) == v for k, v in self.grant.items())


def exchange(installation, checker, payload):
    client, server = socket.socketpair()
    with client, server:
        client.sendall(payload)
        client.shutdown(socket.SHUT_WR)
        provisioner.handle(server, *installation, checker)
        return client.recv(64)


def test_only_current_sessions_can_provision(installation, capsys):
    base, history = installation
    checker = Checker()
    raw = json.dumps(checker.grant).encode()
    for payload in (raw, raw + b"\n\n", raw + b"\n" + raw + b"\n",
                    b"[" + raw + b"]\n", b" " * 512 + b"\n", b"\xff\n",
                    b'{"role":"User",' + raw[1:] + b"\n"):
        assert not exchange(installation, checker, payload)
    for field, value in (("role", "admin"), ("user_id", "someone"), ("app_id", "another"),
                         ("session_id", None), ("key", "unexpected")):
        payload = json.dumps({**checker.grant, field: value}).encode() + b"\n"
        assert not exchange(installation, checker, payload)
    assert checker.calls == 0
    stale = json.dumps({**checker.grant, "session_id": secrets.token_urlsafe(32)}).encode()
    assert not exchange(installation, checker, stale + b"\n")
    assert checker.calls > 0
    assert not audit(base)
    for _ in range(2):
        assert exchange(installation, checker, raw + b"\n") == b"OK\n"
    row, = audit(base)
    assert row[0] == checker.grant["user_id"]
    provision_store.verify(base, history)
    log = capsys.readouterr()
    for private in (row[0], row[1], checker.grant["session_id"], str(history)):
        assert private not in log.out + log.err


def test_foreign_peer_and_non_systemd_launch_denied(installation, monkeypatch):
    base, history = installation
    with monkeypatch.context() as patch:
        other = os.geteuid() + 1
        patch.setattr(os, "geteuid", lambda: other)
        client, peer = socket.socketpair()
        with client, peer, pytest.raises(PermissionError):
            provisioner._identity(peer)
    assert not audit(base)
    monkeypatch.setenv("CFOR_ACCESS_MODE", "usermgr")
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(base))
    monkeypatch.setenv("CFOR_PROVISION_SOCKET", str(history))
    with pytest.raises(SystemExit):
        provisioner.main(["serve", "--history", str(history)])
