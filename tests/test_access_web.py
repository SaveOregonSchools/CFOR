"""All users, keys, legacy history and campaign data here are disposable."""
import io
import json
import os
import re
import secrets
import sqlite3
import sys
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from werkzeug.datastructures import MultiDict

from cfor import common, migrate, review_store, web, workspaces
from cfor.access import ConfigurationError, provision, register
from cfor.queries import _ask_runs as runs
from cfor.queries import ask_database as ask

ORIGIN = "https://manager.example.test"
MOUNT = ORIGIN + "/cfor/"
CASES = "/investigations"
SWITCH = CASES + "/workspace"
SOURCE = "investigation_patterns"


def finding(name, notes):
    payload = {"pattern_type": name, "explanation": "Evidence for " + name}
    return {
        "source_module": SOURCE, "finding_id": review_store.stable_finding_id(SOURCE, payload),
        "investigation_name": name, "review_label": "follow_up", "finding_json": json.dumps(payload),
        "notes": notes,
    }


class Browser:
    """Only simulate the proxy's verified input. The real client parses all headers."""
    def __init__(self, site, uid, role):
        self.site = site
        self.client = site.app.test_client()
        self.headers = {
            "X-CFOR-Proxy": site.proxy, "X-Forwarded-Proto": "https", "X-Forwarded-Prefix": "/cfor",
            "X-UserMgr-Id": uid, "X-UserMgr-App": "cfor", "X-UserMgr-Role": role,
            "X-UserMgr-Session": secrets.token_urlsafe(32),
        }
        assert self.get(CASES).status_code == 200

    def get(self, path):
        return self.client.get(path, headers=self.headers, base_url=MOUNT)

    def post(self, path, data=None, *, origin=ORIGIN, **fields):
        if data is None:
            data = {"csrf_token": self.session()["csrf"], **fields}
        return self.client.post(path, headers={**self.headers, "Origin": origin}, data=data, base_url=MOUNT)

    def cookie(self):
        return self.client.get_cookie("cfor_session", domain="manager.example.test", path="/cfor/").value

    def session(self):
        return self.site.app.session_interface.get_signing_serializer(self.site.app).loads(self.cookie())


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.delenv("SSLKEYLOGFILE", raising=False)
    client = pytest.importorskip("usermgr_client", reason="install UserMgr client to test protected mode")
    base = tmp_path / "reviews" / "shared.db"
    monkeypatch.setenv("CFOR_ACCESS_MODE", "usermgr")
    monkeypatch.setenv("USERMGR_ORIGIN", ORIGIN)
    proxy = secrets.token_urlsafe(32)
    for setting, value in [("CFOR_PROXY_KEY_FILE", proxy), ("CFOR_RECHECK_KEY_FILE", secrets.token_urlsafe(32))]:
        path = tmp_path / setting
        path.write_text(value)
        path.chmod(0o600)
        monkeypatch.setenv(setting, str(path))
    state = SimpleNamespace(proxy=proxy, base=base, active=True)
    # Exercise a genuine pre-cutover workspace with no accounts DB online.
    migrate.initialize_standalone(base)
    workspaces.users_dir(base).mkdir(mode=0o700)
    private = workspaces.workspace_file(base, "a" * 48)
    migrate._create_reviews(private)
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(private))
    old = finding("Historic", "old private note")
    review_store.save_finding_review(**old)
    with closing(sqlite3.connect(private)) as db, db:
        db.execute("UPDATE finding_reviews SET ai_summary='old brief', ai_model='demo'")
    snapshot = tmp_path / "legacy.sqlite3"
    with closing(sqlite3.connect(snapshot)) as db:
        db.executescript("""
            PRAGMA user_version=1;
            CREATE TABLE identities(id,username,temporary);
            CREATE TABLE memberships(app,account,role,enabled);
            CREATE TABLE cfor_review_keys(account,workspace);
            INSERT INTO identities VALUES (9,'legacy-owner',0);
            INSERT INTO memberships VALUES ('cfor',9,'User',1);
        """)
        db.execute("INSERT INTO cfor_review_keys VALUES(9,?)", (private.stem,))
        db.commit()
    uid = str(uuid4())
    plan = migrate.inventory(base, snapshot)
    plan["identities"][0].update(uuid=uid, verified=True, approve=True)
    migrate.apply(base, snapshot, plan)
    snapshot.rename(tmp_path / "offline.sqlite3")
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(base))
    review_store.create_investigation("Team", "shared admin notes")
    state.private = private
    other, admin = str(uuid4()), str(uuid4())
    for new in (other, admin):
        migrate.provision(base, new)
    monkeypatch.setattr(client.Revalidator, "is_active", lambda self, actor: state.active)
    state.app = web.create_app()
    state.app.add_url_rule("/unknown", view_func=lambda: "unlisted")
    state.user = Browser(state, uid, "User")
    state.other = Browser(state, other, "User")
    state.admin = Browser(state, admin, "Admin")
    return state


def test_missing_unknown_or_incomplete_configuration_never_opens(monkeypatch):
    monkeypatch.delenv("CFOR_ACCESS_MODE", raising=False)
    with pytest.raises(ConfigurationError):
        web.create_app()
    for mode in ("", "personal", "USERMGR", "usermgr "):
        monkeypatch.setenv("CFOR_ACCESS_MODE", mode)
        with pytest.raises(ConfigurationError):
            web.create_app()
    monkeypatch.setenv("CFOR_ACCESS_MODE", "usermgr")
    monkeypatch.delenv("CFOR_RECHECK_KEY_FILE", raising=False)
    with pytest.raises(ConfigurationError):
        web.create_app()
    monkeypatch.setitem(sys.modules, "usermgr_client", SimpleNamespace(trusted_identity=lambda *a: None))
    with pytest.raises(ConfigurationError):
        web.create_app()


def test_local_only_no_account_routes_or_workspace_switch(web):
    app = web.create_app()
    client = app.test_client()
    page = client.get(CASES)
    assert page.status_code == 200 and "Standalone" in page.text
    assert "/usermgr/" not in page.text and SWITCH not in page.text
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text)[1]
    assert client.post(SWITCH, data={"workspace": "personal", "csrf_token": csrf}).status_code == 403
    assert client.post("/refresh", data={"csrf_token": csrf}).status_code == 302
    assert client.post("/refresh", data={"qkey": "example"}).status_code == 403
    for path in ("/login", "/password", "/accounts", "/logout"):
        assert client.get(path).status_code == 404
        assert client.post(path).status_code == 404
    assert client.get("/", base_url="http://outside.test/").status_code == 403
    assert client.get("/", environ_overrides={"REMOTE_ADDR": "192.0.2.10"}).status_code == 403
    assert client.get("/", headers={"X-Forwarded-Proto": "https"}).status_code == 403


def test_standalone_refuses_private_or_protected_files_and_never_initializes(tmp_path, monkeypatch):
    shared = tmp_path / "shared.db"
    migrate.initialize(shared)
    private = migrate.provision(shared, str(uuid4()))
    missing = tmp_path / "missing.db"
    monkeypatch.setenv("CFOR_ACCESS_MODE", "standalone")
    for database in [shared, private, missing]:
        monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(database))
        assert web.create_app().test_client().get(CASES).status_code in (403, 503)
    assert not missing.exists()


def test_registration_is_operator_only(monkeypatch, capsys):
    token, calls = secrets.token_urlsafe(32), []
    monkeypatch.setitem(sys.modules, "usermgr_client",
                        SimpleNamespace(register_app=lambda *a: calls.append(a), RegistrationError=ValueError))
    monkeypatch.setattr(sys, "argv", ["cfor-register", "--origin", ORIGIN])
    monkeypatch.setattr(sys, "stdin", io.StringIO(token + "\n"))
    register.main()
    assert calls == [(ORIGIN, "cfor", "CFOR", "/cfor/", token)]
    assert token not in capsys.readouterr().out


def test_proxy_required_for_every_route_and_method(site):
    app = site.app
    direct = app.test_client()
    for rule in app.url_map.iter_rules():
        path = re.sub(r"<[^>]+>", "example", rule.rule)
        for method in rule.methods:
            assert direct.open(path, method=method, base_url=MOUNT).status_code == 403
    admin = site.admin
    assert admin.get("/unknown").status_code == 403
    assert admin.get("/refresh").status_code == 405
    for path in ("/login", "/password", "/accounts", "/logout", "/register"):
        assert admin.get(path).status_code == 404
    for header, value in [
        ("X-CFOR-Proxy", ""), ("X-CFOR-Proxy", "wrong"), ("X-UserMgr-Id", "1"),
        ("X-UserMgr-App", "other"), ("X-UserMgr-Session", ""), ("X-UserMgr-Role", "admin"),
        ("X-UserMgr-Role", "User,Admin"), ("X-Forwarded-Prefix", "/wrong"),
        ("X-Forwarded-Proto", "http"), ("Authorization", "Bearer x"),
        ("Cookie", "other=unfiltered"),
    ]:
        raw = app.test_client(use_cookies=False)
        assert raw.get(CASES, base_url=MOUNT, headers={**admin.headers, header: value}).status_code == 403
    assert direct.get(CASES, base_url="https://outside.test", headers=admin.headers).status_code == 403
    assert direct.get(CASES, base_url=MOUNT, headers=admin.headers).status_code == 200
    assert admin.client.open(CASES, method="DELETE", headers=admin.headers, base_url=MOUNT).status_code == 405


def test_secure_cookies_origin_csrf_and_duplicate_form_fields(site):
    user = site.user
    result = site.app.test_client().get(CASES, headers=user.headers, base_url=MOUNT)
    cookie = result.headers["Set-Cookie"]
    assert all(s in cookie for s in ("cfor_session=", "Secure", "HttpOnly", "SameSite=Lax", "Path=/cfor/"))
    assert "Domain=" not in cookie and set(user.session()) == {"state", "csrf"}
    assert "no-store" in result.headers["Cache-Control"]
    assert ORIGIN + "/usermgr/account" in result.text and ORIGIN + "/usermgr/signout" in result.text
    assert 'href="/cfor/static/' in result.text
    token = user.session()["csrf"]
    for origin in ("", "null", "https://other.test"):
        assert user.post("/ask/cancel", origin=origin).status_code == 403
    assert user.post("/ask/cancel", data={"csrf_token": [token, token]}).status_code == 403
    assert user.post("/ask/cancel", data=MultiDict([
        ("csrf_token", token), ("job", "first"), ("job", "second")
    ])).status_code == 400
    assert user.post("/ask/cancel?q=1").status_code == 400
    assert user.get(CASES + "?id=1&id=2").status_code == 400
    assert user.client.post("/ask/cancel", headers={**user.headers, "Origin": ORIGIN},
                            base_url=MOUNT, json={"csrf_token": token}).status_code == 415


def test_separate_app_port_pins_each_origin_and_preserves_roles(site, monkeypatch):
    import usermgr_client

    manager = ORIGIN + ":7443"
    app_origin = ORIGIN + ":7444"
    mount = app_origin + "/cfor/"
    monkeypatch.setenv("USERMGR_ORIGIN", manager)
    monkeypatch.setenv("CFOR_ORIGIN", app_origin)
    original = usermgr_client.Revalidator
    destinations = []

    def revalidator(origin, app_id, key):
        destinations.append((origin, app_id))
        return original(origin, app_id, key)

    monkeypatch.setattr(usermgr_client, "Revalidator", revalidator)
    app = web.create_app()
    assert destinations == [(manager, "cfor")]
    for wrong in (manager, ORIGIN, ORIGIN + ":7445", "https://other.example.test:7444"):
        assert app.test_client().get(CASES, base_url=wrong, headers=site.admin.headers).status_code == 403
    for browser in (site.user, site.admin):
        client = app.test_client()
        headers = browser.headers
        page = client.get(CASES, base_url=mount, headers=headers)
        assert page.status_code == 200
        assert manager + "/usermgr/account" in page.text and manager + "/usermgr/signout" in page.text
        assert app_origin + "/usermgr/" not in page.text
        assert 'href="/cfor/static/' in page.text
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text)[1]
        for wrong in (manager, ORIGIN, app_origin + "/", "null", None):
            sent = {**headers, "Origin": wrong} if wrong is not None else headers
            assert client.post("/ask/cancel", base_url=mount, headers=sent,
                               data={"csrf_token": csrf}).status_code == 403
        valid = {**headers, "Origin": app_origin}
        assert client.post("/ask/cancel", base_url=mount, headers=valid,
                           data={"csrf_token": csrf}).status_code == 200
        result = client.post(SWITCH, base_url=mount, headers=valid,
                             data={"csrf_token": csrf, "workspace": "personal"})
        if browser is site.admin:
            assert result.status_code == 303 and result.location == "/cfor/investigations"
        else:
            assert result.status_code == 403


def test_app_origin_must_be_a_canonical_https_origin_on_the_manager_host(site, monkeypatch):
    for invalid in (
        "", "http://manager.example.test:7444", "https://other.example.test",
        "https://manager.example.test@other.example.test", "https://user@manager.example.test",
        ORIGIN + ":0", ORIGIN + ":65536", ORIGIN + ":07444", ORIGIN + ":443",
        ORIGIN + ":7444/cfor/", ORIGIN + "?query", ORIGIN + "#fragment", ORIGIN + "\n",
    ):
        monkeypatch.setenv("CFOR_ORIGIN", invalid)
        with pytest.raises(ConfigurationError):
            web.create_app()


def test_role_permissions_and_query_allowlists(site, monkeypatch):
    user, admin = site.user, site.admin
    assert user.post(SWITCH, workspace="shared").status_code == 403
    assert user.post("/refresh").status_code == 403
    assert admin.post("/refresh").status_code == 302
    assert 'name="model"' in admin.get("/query/ask_database").text
    assert 'name="model"' not in user.get("/query/ask_database").text
    assert set(web.ICONS) == web.USER_QUERIES
    monkeypatch.setitem(web.REGISTRY, "other", SimpleNamespace(META={"name": "Extra test plugin"}))
    assert "Extra test plugin" in admin.get("/").text
    assert "Extra test plugin" not in user.get("/").text
    assert user.get("/query/other").status_code == 403
    for path in ("/select", "/run", "/export"):
        assert user.post(path, qkey="other").status_code == 403
    for path in ("/query/ask_database", "/export", "/run"):
        assert user.post(path, qkey="ask_database", model="other").status_code == 403
    assert user.post("/query/ask_database", qkey="saved_findings").status_code == 400
    assert user.post("/ask/cancel", owner="other").status_code == 400


def test_outside_money_regular_user_scope_and_export(site):
    from test_outside_money import load, tx
    from test_outside_rank import register

    load(tx(1, 180, "CA", filer="10", day="2024-12-31"))
    register("10")
    with closing(sqlite3.connect(common.DB_PATH)) as db:
        db.executescript("""
            CREATE TABLE filers(filer_id, filer);
            INSERT INTO filers VALUES ('10','Sample Committee');
        """)
    user = site.user
    path = "/query/outside_money"
    assert 'href="/cfor/query/outside_money"' in user.get("/").text
    page = user.get(path)
    assert page.status_code == 200
    assert 'action="/cfor/query/outside_money"' in page.text
    assert 'data-search-url="/cfor/org-search"' in page.text and '$180.00' in page.text
    assert user.post("/org-search", query="Sample").json["results"][0]["id"] == "10"
    assert 'formaction="/cfor/export"' in page.text
    assert 'href="/cfor/investigations">My personal cases</a>' in page.text
    assert user.post(path, qkey="saved_findings").status_code == 400
    assert user.post("/export", data={"qkey": "outside_money"}).status_code == 403
    invalid = user.post(
        "/export", qkey="outside_money", start_date="2024-12-31", end_date="2024-01-01"
    )
    assert invalid.status_code == 400 and invalid.mimetype == "text/html"
    assert 'role="alert"' in invalid.text and "Content-Disposition" not in invalid.headers
    site.active = False
    assert user.post("/org-search", query="Sample").status_code == 403
    assert user.get(path).status_code == 403


def test_history_new_writes_and_cross_user_denials(site):
    user, admin, other = site.user, site.admin, site.other
    case = CASES + "/" + review_store.investigation_key("Historic")
    assert "shared admin notes" in admin.get(CASES).text
    assert "shared admin notes" not in user.get(CASES).text
    assert "old private note" in user.get(case).text
    assert "old brief" in user.get(case + "/report").text
    assert "Evidence for Historic" in user.get(case + "/evidence.csv").text
    old = finding("Historic", "unwanted")
    for outsider in (admin, other):
        for suffix in ("", "/report", "/evidence.csv"):
            assert outsider.get(case + suffix).status_code == 404
        assert outsider.post(f"/reviews/{old['finding_id']}/ai-brief").status_code == 404
        assert outsider.post(f"/reviews/{old['finding_id']}/update", **old).status_code == 400
        assert "old private note" not in outsider.get("/query/saved_findings").text
        assert "old private note" not in outsider.post("/export", qkey="saved_findings").text
    new = finding("New finding", "confidential")
    assert user.post("/reviews/save", **new).status_code == 302
    assert "confidential" in user.post("/export", qkey="saved_findings").text
    assert other.post("/reviews/save", **dict(new, notes="another-note")).status_code == 302
    assert "another-note" not in user.get("/query/saved_findings").text
    assert admin.post(SWITCH, workspace="personal").status_code == 303
    assert admin.get(case).status_code == 404 and "shared admin notes" not in admin.get(CASES).text
    assert admin.post("/reviews/save", **new).status_code == 302
    assert admin.post(SWITCH, workspace="shared").status_code == 303
    assert "confidential" not in admin.get("/query/saved_findings").text
    assert "shared admin notes" in admin.get(CASES).text
    with closing(sqlite3.connect(site.private)) as db:
        assert db.execute("SELECT count(*) FROM finding_reviews").fetchone() == (2,)


def test_unknown_uuid_missing_database_and_outage_do_not_fall_back(site):
    user = site.user
    site.active = False
    assert user.get(CASES).status_code == 403
    site.active = True
    assert "Historic" in user.get(CASES).text
    uid = user.headers["X-UserMgr-Id"]
    user.headers["X-UserMgr-Id"] = str(uuid4())
    assert user.get(CASES).status_code == 503
    user.headers["X-UserMgr-Id"] = uid
    site.private.rename(site.private.with_suffix(".saved"))
    page = user.get(CASES)
    assert page.status_code == 503 and site.private.stem not in page.text
    assert not site.private.exists()


@pytest.fixture
def first_login(site, tmp_path, monkeypatch):
    # Mock the socket itself. A full pytest path can exceed the Unix path limit.
    path = os.path.join(tmp_path.anchor, "test", "helper.sock")
    monkeypatch.setenv("CFOR_PROVISION_SOCKET", path)
    calls = []

    def helper(socket_path, identity):
        assert socket_path == path
        calls.append(identity)
        migrate.provision(site.base, identity.user_id)

    monkeypatch.setattr(provision, "request_workspace", helper)
    app = web.create_app()
    app.add_url_rule("/unknown", view_func=lambda: "unlisted")
    headers = {**site.user.headers, "X-UserMgr-Id": str(uuid4())}
    return SimpleNamespace(client=app.test_client(), headers=headers, calls=calls)


def test_provision_socket_opt_in_and_standalone_isolation(site, tmp_path, monkeypatch):
    monkeypatch.setattr(provision, "request_workspace", lambda *args: pytest.fail("unexpected helper"))
    headers = {**site.admin.headers, "X-UserMgr-Id": str(uuid4())}
    assert site.app.test_client().get(CASES, headers=headers, base_url=MOUNT).status_code == 503
    for path in ("", "helper.sock", str(tmp_path) + os.sep, str(tmp_path / ".." / "helper.sock"),
                 str(tmp_path / ("x" * 108)), str(tmp_path / "helper.sock") + "\n"):
        monkeypatch.setenv("CFOR_PROVISION_SOCKET", path)
        with pytest.raises(ConfigurationError, match="CFOR_PROVISION_SOCKET"):
            web.create_app()
    local = tmp_path / "local" / "reviews.db"
    migrate.initialize_standalone(local)
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(local))
    monkeypatch.setenv("CFOR_ACCESS_MODE", "standalone")
    assert web.create_app().test_client().get(CASES).status_code == 200


@pytest.mark.parametrize("role", ["User", "Admin"])
def test_first_login_requests_one_verified_workspace_then_uses_normal_binding(site, first_login, role):
    client, headers = first_login.client, first_login.headers
    headers["X-UserMgr-Role"] = role
    page = client.get(CASES, headers=headers, base_url=MOUNT)
    assert page.status_code == 200 and "Historic" not in page.text
    assert ("shared admin notes" in page.text) == (role == "Admin")
    assert client.get(CASES, headers=headers, base_url=MOUNT).status_code == 200
    identity, = first_login.calls
    assert identity.user_id == headers["X-UserMgr-Id"] and identity.role == role
    assert identity.session_id == headers["X-UserMgr-Session"] and identity.app_id == "cfor"
    assert workspaces.personal_path(site.base, identity.user_id).is_file()


def test_first_login_at_a_direct_link(site, first_login):
    client = first_login.client
    admin = {**site.admin.headers, "X-UserMgr-Id": str(uuid4())}
    shared_case = CASES + "/" + review_store.investigation_key("Team")
    assert client.get(shared_case, headers=admin, base_url=MOUNT).status_code == 200
    assert client.get("/query/saved_findings", headers=first_login.headers, base_url=MOUNT).status_code == 200
    assert [user.role for user in first_login.calls] == ["Admin", "User"]


def test_first_login_requires_valid_authenticated_get(site, first_login):
    client, headers = first_login.client, first_login.headers
    for method, path, status in (
        ("GET", "/unknown", 403), ("GET", "/absent", 404), ("GET", "/refresh", 405),
        ("GET", "/static/missing.css", 404), ("GET", "/query/unlisted", 403),
        ("GET", CASES + "/missing", 404), ("GET", CASES + "?x=1&x=2", 400),
        ("HEAD", CASES, 503), ("POST", "/ask/cancel", 503), ("POST", SWITCH, 403),
    ):
        response = client.open(path, method=method, headers=headers, base_url=MOUNT)
        assert response.status_code == status, (method, path)
    assert client.get(CASES, headers=headers, data="unexpected", base_url=MOUNT).status_code == 400
    admin = {**headers, "X-UserMgr-Role": "Admin"}
    assert client.get("/query/unlisted", headers=admin, base_url=MOUNT).status_code == 404
    for field in ("X-CFOR-Proxy", "X-UserMgr-Session", "X-UserMgr-Id", "X-Forwarded-Prefix"):
        assert client.get(CASES, headers={**headers, field: ""}, base_url=MOUNT).status_code == 403
    site.active = False
    assert client.get(CASES, headers=headers, base_url=MOUNT).status_code == 403
    assert first_login.calls == []


def test_first_login_never_repairs_a_sealed_or_broken_binding(site, first_login):
    client = first_login.client
    headers = site.user.headers
    uid = headers["X-UserMgr-Id"]
    mapping = workspaces.map_path(site.base)
    assert client.get(CASES, headers=headers, base_url=MOUNT).status_code == 200
    with closing(sqlite3.connect(mapping)) as db, db:
        db.execute("UPDATE bindings SET sealed=1 WHERE uuid=?", (uid,))
    assert client.get(CASES, headers=headers, base_url=MOUNT).status_code == 503
    with closing(sqlite3.connect(mapping)) as db, db:
        db.execute("UPDATE bindings SET sealed=0 WHERE uuid=?", (uid,))
    site.private.rename(site.private.with_suffix(".saved"))
    assert client.get(CASES, headers=headers, base_url=MOUNT).status_code == 503
    assert not site.private.exists()
    assert first_login.calls == []


def test_first_login_needs_an_intact_map_and_review_set(site, first_login):
    def unavailable():
        assert first_login.client.get(CASES, headers=first_login.headers, base_url=MOUNT).status_code == 503
        assert first_login.calls == []

    mapping = workspaces.map_path(site.base)
    for path in (site.base, workspaces.users_dir(site.base), mapping):
        saved = path.rename(path.with_name(path.name + ".saved"))
        unavailable()
        assert not path.exists()
        saved.rename(path)
    with closing(sqlite3.connect(mapping)) as db:
        db.execute("PRAGMA user_version=2")
    unavailable()
    with closing(sqlite3.connect(mapping)) as db:
        db.executescript("PRAGMA user_version=1; ALTER TABLE bindings RENAME TO missing;")
    unavailable()
    with closing(sqlite3.connect(mapping)) as db:
        db.execute("CREATE VIEW bindings AS SELECT * FROM missing")
    unavailable()


def test_first_login_needs_helper_success_active_grant_and_a_verified_binding(
        site, first_login, monkeypatch, caplog):
    client, headers = first_login.client, first_login.headers

    def offline(*args):
        raise workspaces.WorkspaceError("offline")

    monkeypatch.setattr(provision, "request_workspace", offline)
    assert client.get(CASES, headers=site.user.headers, base_url=MOUNT).status_code == 200
    assert client.get(CASES, headers=headers, base_url=MOUNT).status_code == 503
    monkeypatch.setattr(provision, "request_workspace", lambda *args: None)
    assert client.get(CASES, headers=headers, base_url=MOUNT).status_code == 503
    monkeypatch.setattr(provision, "request_workspace", lambda *args: setattr(site, "active", False))
    assert client.get(CASES, headers=headers, base_url=MOUNT).status_code == 403
    assert headers["X-UserMgr-Session"] not in caplog.text


def test_provision_client_bounded_request_and_exact_response(tmp_path, monkeypatch):
    actor = SimpleNamespace(user_id=str(uuid4()), app_id="cfor", role="User",
                            session_id=secrets.token_urlsafe(32))
    transport = MagicMock()
    monkeypatch.setattr(provision, "socket", transport)
    regular = tmp_path / "regular"
    regular.touch()
    with pytest.raises(workspaces.WorkspaceError):
        provision.request_workspace(str(regular), actor)
    transport.socket.assert_not_called()
    monkeypatch.setattr(provision, "_private_socket", lambda path: None)
    stream = transport.socket.return_value.__enter__.return_value
    stream.recv.side_effect = [b"O", b"K\n", b""]
    provision.request_workspace("test.sock", actor)
    transport.socket.assert_called_once_with(transport.AF_UNIX, transport.SOCK_STREAM)
    stream.connect.assert_called_once_with("test.sock")
    stream.shutdown.assert_called_once_with(transport.SHUT_WR)
    payload, = stream.sendall.call_args.args
    assert payload.endswith(b"\n") and payload.count(b"\n") == 1
    assert json.loads(payload.decode("ascii")) == vars(actor)
    assert [c.args[0] for c in stream.recv.call_args_list] == [4, 3, 1]
    assert all(0 < c.args[0] <= 10 for c in stream.settimeout.call_args_list)
    for replies in ([b""], [b"OK", b""], [b"OK\n", b"x"], [b"FAIL"], [TimeoutError()], [OSError()]):
        stream.recv.side_effect = replies
        with pytest.raises(workspaces.WorkspaceError) as exc:
            provision.request_workspace("test.sock", actor)
        assert actor.session_id not in str(exc.value)


def test_offline_operations_never_replace_missing_migrated_files(site, monkeypatch):
    for path in (site.private, site.base):
        path.rename(path.with_suffix(".saved"))
        monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(path))
        with pytest.raises(workspaces.WorkspaceError):
            review_store.create_investigation("Should not exist")
        assert not path.exists()


def test_commit_is_rolled_back_on_loss_of_authorization(site, monkeypatch):
    original = review_store._ensure_investigation

    def revoke(*args, **kwargs):
        key = original(*args, **kwargs)
        site.active = False
        return key

    monkeypatch.setattr(review_store, "_ensure_investigation", revoke)
    assert site.user.post("/reviews/save", **finding("Revoked", "not committed")).status_code == 403
    site.active = True
    assert "Revoked" not in site.user.get(CASES).text


def test_large_review_can_commit_after_sqlite_spills_pages(site, monkeypatch):
    connect = review_store.connect_reviews

    def small_cache():
        db = connect()
        db.execute("PRAGMA cache_size=2")
        return db

    monkeypatch.setattr(review_store, "connect_reviews", small_cache)
    payload = {"pattern_type": "Large", "transaction_ids": "1," * 50000}
    result = site.user.post("/reviews/save", source_module=SOURCE, investigation_name="Attached",
                            finding_id=review_store.stable_finding_id(SOURCE, payload),
                            finding_json=json.dumps(payload))
    assert result.status_code == 302
    with closing(sqlite3.connect(site.private)) as db:
        assert db.execute("SELECT length(transaction_ids) FROM finding_reviews "
                          "WHERE investigation_name='Attached'").fetchone() == (100000,)


@pytest.mark.parametrize("change", ["user", "login", "role", "workspace"])
def test_state_rotation_clears_ask_rejects_stale_forms_and_replayed_cookie(site, change):
    common.DB_PATH.touch()
    browser = site.admin
    cookie = browser.cookie()
    before = browser.session()
    with browser.client:
        assert browser.get(CASES).status_code == 200
        with runs.running(None):
            token = runs.remember(SimpleNamespace(headers=["name"], rows=[("private",)]), runs.release())
    assert "private" in browser.post("/export", qkey="ask_database", run_id=token).text
    if change == "user":
        browser.headers["X-UserMgr-Id"] = site.other.headers["X-UserMgr-Id"]
    elif change == "login":
        browser.headers["X-UserMgr-Session"] = secrets.token_urlsafe(32)
    elif change == "role":
        browser.headers["X-UserMgr-Role"] = "User"
    else:
        assert browser.post(SWITCH, workspace="personal").status_code == 303
    assert browser.post("/ask/cancel", data={"csrf_token": before["csrf"], "job": "abc"}).status_code == 403
    assert browser.get(CASES).status_code == 200
    assert before["state"] != browser.session()["state"] and token not in runs._answers
    assert browser.post("/export", qkey="ask_database", run_id=token).status_code == 400
    browser.client.set_cookie("cfor_session", cookie, domain="manager.example.test", path="/cfor/")
    assert browser.post("/ask/cancel", data={"csrf_token": before["csrf"]}).status_code == 403


def test_user_sql_cannot_read_private_tables_paths_or_model_endpoints(site, monkeypatch):
    user = site.user
    with closing(sqlite3.connect(common.DB_PATH)) as db:
        db.executescript("""
            CREATE TABLE source_file_manifest(source_filename TEXT, source_path TEXT);
            INSERT INTO source_file_manifest VALUES ('public-file.csv', 'private-path');
            CREATE TABLE identities(password_hash TEXT);
            INSERT INTO identities VALUES ('private-hash');
        """)
    for field, table in (("source_path", "source_file_manifest"), ("password_hash", "identities"),
                         ("source_filename", "source_file_manifest")):
        response = user.post("/query/ask_database", sql_mode="manual",
                             manual_sql=f"SELECT {field} FROM {table} LIMIT 1")
        assert response.status_code == 200
        assert b"private-path" not in response.data and b"private-hash" not in response.data
        assert (b"public-file.csv" in response.data) == (field == "source_filename")
    monkeypatch.setattr(ask, "OLLAMA_MODEL", "default")
    monkeypatch.setattr(ask, "OLLAMA_ENDPOINTS", ["http://private-endpoint.example"])
    monkeypatch.setattr(ask.urllib.request, "urlopen", lambda *a, **kw: (_ for _ in ()).throw(OSError()))
    page = user.post("/query/ask_database", sql_mode="generate", question="List committee ids")
    assert b"private-endpoint" not in page.data and b"Ollama" in page.data
