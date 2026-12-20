"""Opt in with CFOR_TEST_USERMGR=1 and the UserMgr server and client on sys.path.

Both applications use their real WSGI handlers and temporary stores. The HTTPS
transport and Nginx header selection are simulated here, never a live service.
"""

import json
import os
import re
import secrets
import socket
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import pytest

ORIGIN = "https://manager.example.test"
MOUNT = "/cfor"
CASES = "/investigations"


def _manager_transport(manager):
    """Connect the unmodified UserMgr client to a cookie-free service caller."""
    class Connection:
        offline = False

        def __init__(self, host, port, *, timeout, context):
            assert (host, port) == ("manager.example.test", 443)
            assert context.check_hostname and 0 < timeout <= 10

        def request(self, method, path, body, headers):
            assert method == "POST" and path in ("/usermgr/api/register", "/usermgr/api/revalidate")
            if self.offline:
                raise TimeoutError
            response = manager.test_client(use_cookies=False).post(
                path, base_url=ORIGIN, headers=headers, data=body
            )
            self.response = SimpleNamespace(
                status=response.status_code,
                read=lambda limit: response.data[:limit],
                getheader=response.headers.get,
            )

        def getresponse(self):
            return self.response

        def close(self):
            pass

    return Connection


def _token(page, name="csrf_token"):
    assert page.status_code == 200
    return re.search(rf'name="{name}" value="([^"]+)"', page.text)[1]


def _submit(browser, path, form, **data):
    result = browser.post(
        "/usermgr/" + path, headers={"Origin": ORIGIN},
        data={"csrf": _token(form, "csrf"), **data},
    )
    assert result.status_code == 303
    return result


def _login(manager, name, password, factor):
    import pyotp

    browser = manager.test_client()
    login = browser.get("/usermgr/login")
    totp = pyotp.TOTP(factor)
    if 'name="otp"' in login.text:
        # Older pinned UserMgr revisions collect both factors on one form.
        result = _submit(browser, "login", login, username=name, password=password, otp=totp.now())
    else:
        challenge = _submit(browser, "login", login, username=name, password=password)
        assert challenge.location == "/usermgr/login/code"
        assert browser.get("/usermgr/").location == "/usermgr/login"
        code_form = browser.get(challenge.location)
        assert 'name="otp"' in code_form.text
        result = _submit(browser, "login/code", code_form, otp=totp.now())
    assert result.location == "/usermgr/"
    return browser


def _check(browser, path=CASES):
    return browser.get("/internal/check/cfor", headers={"X-Original-URI": MOUNT + path})


def _headers(check, proxy_key):
    assert check.status_code == 204
    return {
        **{k: v for k, v in check.headers if k.lower().startswith("x-usermgr-")},
        "X-CFOR-Proxy": proxy_key,
        "X-Forwarded-Proto": "https",
        "X-Forwarded-Prefix": MOUNT,
    }


@pytest.fixture(params=[
    "manual",
    pytest.param("first-login", marks=pytest.mark.skipif(
        sys.platform != "linux", reason="the provisioning service checks Linux peer credentials",
    )),
])
def workspaces(request, tmp_path, monkeypatch):
    """Use the real Unix stream protocol for the opt-in automatic setup."""
    from usermgr.recheck import issue_key

    from cfor.migrate import initialize

    monkeypatch.delenv("SSLKEYLOGFILE", raising=False)
    monkeypatch.delenv("CFOR_PROVISION_SOCKET", raising=False)
    recheck_file = tmp_path / "keys" / "recheck"
    monkeypatch.setenv("USERMGR_RECHECK_HASHES", issue_key("cfor", recheck_file))
    monkeypatch.setenv("CFOR_RECHECK_KEY_FILE", str(recheck_file))
    base = tmp_path / "reviews" / "work.db"
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(base))
    initialize(base)
    if request.param == "manual":
        yield base, False
        return

    from usermgr_client import Revalidator

    from cfor import provision_store, provisioner

    history = tmp_path / "ledger" / "history.db"
    history.parent.mkdir(mode=0o700)
    provision_store.seed(base, history)
    checker = Revalidator(ORIGIN, "cfor", recheck_file.read_text(encoding="ascii").strip())
    path = tmp_path / "provision.sock"
    stop = Event()

    def serve(listener):
        requests = 0
        while not stop.is_set():
            try:
                conn, _ = listener.accept()
            except TimeoutError:
                continue
            requests += 1
            provisioner.handle(conn, base, history, checker)
        return requests

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener, ThreadPoolExecutor(1) as pool:
        listener.bind(str(path))
        path.chmod(0o600)
        listener.listen()
        listener.settimeout(0.1)
        monkeypatch.setenv("CFOR_PROVISION_SOCKET", str(path))
        worker = pool.submit(serve, listener)
        try:
            yield base, True
        finally:
            stop.set()
    # No repeat provisioning on refresh, role changes, restored access or logout.
    assert worker.result() == 1
    provision_store.verify(base, history)


@pytest.mark.skipif(os.getenv("CFOR_TEST_USERMGR") != "1", reason="opt-in real UserMgr test")
def test_registration_mfa_sso_and_revocation(tmp_path, monkeypatch, workspaces):
    import pyotp
    import usermgr
    import usermgr_client
    from usermgr.apps import reserve
    from usermgr.auth import hasher
    from usermgr.store import Store, create_user, keygen

    from cfor import common, web
    from cfor.access.register import register_with_usermgr
    from cfor.migrate import audit, provision
    from cfor.review_store import stable_finding_id

    monkeypatch.delenv("USERMGR_APP_PORTS", raising=False)
    monkeypatch.delenv("CFOR_ORIGIN", raising=False)
    monkeypatch.setattr(common, "DB_PATH", tmp_path / "campaign.db")
    monkeypatch.setenv("CFOR_ACCESS_MODE", "usermgr")
    monkeypatch.setenv("USERMGR_ORIGIN", ORIGIN)
    proxy_key = secrets.token_urlsafe(32)
    proxy_file = tmp_path / "proxy"
    proxy_file.write_text(proxy_key, encoding="ascii")
    proxy_file.chmod(0o600)
    monkeypatch.setenv("CFOR_PROXY_KEY_FILE", str(proxy_file))

    key_file = tmp_path / "keys" / "master"
    keygen(key_file)
    store = Store(tmp_path / "manager" / "test.db", key_file)
    operator, _ = store.initialize("operator")
    credentials = {}
    with store.transaction() as db:
        reader, _ = create_user(db, "reader")
        invitation = reserve(db, "cfor", "/cfor/")
        # Enroll disposable identities before exercising actual passphrase + TOTP sign-in.
        for uid in (operator, reader):
            password, factor = secrets.token_urlsafe(32), pyotp.random_base32()
            credentials[uid] = password, factor
            db.execute(
                "UPDATE users SET password=?,factor=?,invitation=NULL,expires=NULL WHERE id=?",
                (hasher.hash(password), factor, uid),
            )
    manager = usermgr.create_app(store, ORIGIN)
    manager.config.update(
        TESTING=True, SERVER_NAME="manager.example.test", PREFERRED_URL_SCHEME="https"
    )
    transport = _manager_transport(manager)
    monkeypatch.setattr(usermgr_client, "HTTPSConnection", transport)
    assert register_with_usermgr(ORIGIN, invitation)["status"] == "pending"
    assert _check(manager.test_client()).status_code == 403
    admin = _login(manager, "operator", *credentials[operator])
    form = admin.get("/usermgr/")
    _submit(admin, "apps/cfor", form, action="approve")
    assert _check(manager.test_client()).status_code == 401
    assert _check(admin).status_code == 403  # UserMgr management gives no CFOR rights.
    _submit(admin, "users/" + reader, form, action="save", version=1, grant="cfor")

    base, automatic = workspaces
    if not automatic:
        provision(base, reader)
    app = web.create_app()
    backend = app.test_client()
    browser = _login(manager, "reader", *credentials[reader])
    assert browser.get("/usermgr/launch/cfor").location == "/cfor/"

    def through_proxy(path=CASES, **fields):
        headers = _headers(_check(browser, path), proxy_key)
        if fields:
            headers["Origin"] = ORIGIN
        return backend.open(
            path, base_url=ORIGIN + MOUNT + "/", headers=headers,
            method="POST" if fields else "GET", data=fields or None,
        )

    def replay(stale):
        result = backend.get(CASES, base_url=ORIGIN + MOUNT + "/", headers=stale)
        assert result.status_code in (401, 403, 503) and "Reader case" not in result.text

    initial = _headers(_check(browser), proxy_key)
    # Even the manager cannot use a reader's session to obtain an ungranted workspace.
    replay({**initial, "X-UserMgr-Id": operator})
    if automatic:
        assert audit(base) == []
    page = through_proxy()
    csrf = _token(page)
    [binding] = audit(base)
    assert binding[0] == reader
    assert "/usermgr/account" in page.text and "/usermgr/signout" in page.text
    switch = CASES + "/workspace"
    assert through_proxy(switch, csrf_token=csrf, workspace="shared").status_code == 403
    created = through_proxy(CASES + "/create", csrf_token=csrf, name="Reader case")
    assert created.status_code in (302, 303)
    assert created.location.startswith("/cfor/investigations/")
    # Two synthetic evidence lists, each large enough to force a separate CSV batch.
    source = "investigation_patterns"
    for digit in ("1", "2"):
        payload = {"pattern_type": "Sample", "transaction_ids": (digit + ",") * 34000}
        saved = through_proxy(
            "/reviews/save", csrf_token=csrf, source_module=source,
            finding_id=stable_finding_id(source, payload), finding_json=json.dumps(payload),
            investigation_name="Reader case", notes="Private note",
        )
        assert saved.status_code in (302, 303)
    assert "Reader case" in through_proxy().text
    edit = "users/" + reader
    _submit(admin, edit, form, action="save", version=2, grant="cfor", role_cfor="Admin")
    promoted = _headers(_check(browser), proxy_key)
    assert promoted["X-UserMgr-Session"] != initial["X-UserMgr-Session"]
    shared = through_proxy()
    assert "Reader case" not in shared.text
    assert through_proxy(switch, csrf_token=csrf, workspace="personal").status_code == 403
    assert through_proxy(switch, csrf_token=_token(shared), workspace="personal").status_code == 303
    personal = through_proxy()
    assert "Reader case" in personal.text
    assert audit(base) == [binding]
    with through_proxy("/export", qkey="saved_findings", csrf_token=_token(personal)) as export:
        assert export.status_code == 200 and export.mimetype == "text/csv"
        batches = iter(export.response)
        assert next(batches).count(b"Private note") == 1
        _submit(admin, edit, form, action="save", version=3)
        assert list(batches) == []
    assert _check(browser).status_code == 403
    replay(promoted)
    _submit(admin, edit, form, action="save", version=4, grant="cfor")
    restored = _headers(_check(browser), proxy_key)
    assert restored["X-UserMgr-Session"] != initial["X-UserMgr-Session"]
    replay(initial)
    complete = through_proxy("/export", qkey="saved_findings", csrf_token=_token(through_proxy()))
    assert complete.data.count(b"Private note") == 2
    transport.offline = True
    replay(restored)
    transport.offline = False
    assert "Reader case" in through_proxy().text
    _submit(browser, "logout", browser.get("/usermgr/signout"))
    assert _check(browser).status_code == 401
    replay(restored)
    assert audit(base) == [binding]
