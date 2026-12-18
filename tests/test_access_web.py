"""Access checks use real form submissions and independent browser cookies."""

import json
import re
import secrets
import sqlite3
from types import SimpleNamespace

import pytest
from werkzeug.datastructures import MultiDict

from cfor import common, review_store, web
from cfor.access import web as auth
from cfor.access.store import AccountError, Store


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("CFOR_AUTH_SECURE", "0")
    monkeypatch.delenv("CFOR_SECRET_KEY", raising=False)
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(tmp_path / "reviews" / "work.db"))
    monkeypatch.setattr(common, "DB_PATH", tmp_path / "records.db")
    accounts = Store(tmp_path / "auth", "cfor")
    app = web.create_app(accounts)
    return SimpleNamespace(app=app, accounts=accounts, password=secrets.token_urlsafe())


def token(client):
    with client.session_transaction() as data:
        return data["csrf"]


def submit(client, path, **params):
    return client.post(path, data={"csrf_token": token(client), **params})


def sign_in(site, name, password):
    browser = site.app.test_client()
    response = browser.get("/login")
    assert response.status_code == 200
    before = token(browser)
    assert before.encode() in response.data
    result = submit(browser, "/login", username=name, password=password)
    assert result.status_code == 303 and result.location == "/"
    assert before != token(browser)
    return browser


@pytest.fixture
def admin(site):
    site.accounts.initialize("owner", site.password)
    return sign_in(site, "owner", site.password)


def add_user(site, admin, name):
    temp, password = secrets.token_urlsafe(), secrets.token_urlsafe()
    response = submit(admin, "/accounts", action="create", role="User", username=name,
                      new_password=temp, confirm_password=temp)
    assert response.status_code == 303
    user = sign_in(site, name, temp)
    assert user.get("/").location == "/password"
    assert submit(user, "/investigations/create", name="Blocked").status_code == 403
    response = submit(user, "/password", current_password=temp,
                      new_password=password, confirm_password=password)
    assert response.location == "/login"
    assert user.get("/").location == "/login"
    return sign_in(site, name, password), password


def test_setup_has_no_default_user_or_browser_registration(site):
    client = site.app.test_client()
    assert client.get("/").location == "/login"
    page = client.get("/login")
    assert page.status_code == 503 and b"Set up access" in page.data
    assert b"name=\"password\"" not in page.data
    assert b"<form" not in page.data
    assert client.post("/login", data={"username": "someone"}).status_code == 403
    assert client.post("/accounts", data={"action": "create"}).status_code == 401
    assert not site.accounts.path.exists()
    with pytest.raises(AccountError):
        web.create_app(Store(site.accounts.path.parent, "irs990"))


def test_routes_are_closed_by_default_and_block_anonymous_requests(site):
    site.app.add_url_rule("/future", view_func=lambda: "not granted")
    client = site.app.test_client()
    assert client.get("/future").status_code == 403
    assert client.get("/static/accounts.css").status_code == 200
    for rule in site.app.url_map.iter_rules():
        if rule.endpoint in ("login", "static", "<lambda>"):
            continue
        path = re.sub("<[^>]+>", "example", rule.rule)
        for method in rule.methods:
            response = client.open(path, method=method)
            if method in ("GET", "HEAD"):
                assert response.status_code == 302 and response.location == "/login", rule
            else:
                assert response.status_code == 401, rule
            assert "no-store" in response.headers["Cache-Control"]
    assert not site.accounts.path.exists()


def test_transport_session_and_private_error_handling(site, admin, monkeypatch):
    assert admin.get("/", base_url="http://other.example").status_code == 403
    assert admin.get("/", environ_overrides={"REMOTE_ADDR": "192.0.2.1"}).status_code == 403
    monkeypatch.setenv("CFOR_AUTH_SECURE", "1")
    secure = web.create_app(site.accounts).test_client()
    assert secure.get("/login", base_url="http://localhost").status_code == 403
    page = secure.get("/login")
    cookie = page.headers["Set-Cookie"]
    assert all(s in cookie for s in ("cfor_session=", "Secure", "HttpOnly", "SameSite=Lax"))
    assert b"name=\"csrf_token\"" in page.data
    assert "frame-ancestors 'none'" in page.headers["Content-Security-Policy"]
    assert page.headers["Referrer-Policy"] == "no-referrer"
    monkeypatch.setenv("CFOR_SECRET_KEY", "short")
    with pytest.raises(AccountError):
        web.create_app(site.accounts)
    with sqlite3.connect(site.accounts.path) as db:
        db.execute("PRAGMA user_version=99")
    for path in ("/", "/login"):
        error = admin.get(path)
        assert error.status_code == 503 and str(site.accounts.path).encode() not in error.data


def test_login_csrf_duplicate_fields_logout_and_replay(site, admin):
    client = site.app.test_client()
    client.get("/login")
    assert client.post("/login", data={"username": "owner", "password": site.password}).status_code == 403
    fail = submit(client, "/login", username="owner", password="incorrect")
    assert fail.status_code == 401 and b"Sign-in failed" in fail.data and b"incorrect" not in fail.data
    assert client.get("/login?username=owner").status_code == 400
    for rule in site.app.url_map.iter_rules():
        if "POST" in rule.methods:
            path = re.sub("<[^>]+>", "example", rule.rule)
            assert admin.post(path, data={"csrf_token": token(client)}).status_code == 403, rule
    assert admin.post("/logout", json={"csrf_token": token(admin)}).status_code == 415
    assert submit(admin, "/logout?a=1").status_code == 400
    assert admin.get("/?a=1&a=2").status_code == 400
    assert admin.post("/accounts", data=MultiDict([
        ("csrf_token", token(admin)), ("role", "Admin"), ("role", "User")
    ])).status_code == 400
    assert admin.post("/logout", data={"csrf_token": [token(admin)] * 2}).status_code == 403
    old = admin.get_cookie("cfor_session").value
    assert submit(admin, "/logout").location == "/login"
    client.set_cookie("cfor_session", old)
    assert client.get("/").location == "/login"


def test_user_permissions_and_revocation(site, admin, monkeypatch):
    user, password = add_user(site, admin, "author")
    assert user.get("/accounts").status_code == 403
    assert b'href="/accounts"' not in user.get("/").data
    assert b'href="/accounts"' in admin.get("/").data
    for path in ("/accounts", "/refresh", "/investigations/workspace"):
        assert submit(user, path, action="role", role="Admin", username="author").status_code == 403
    assert b'name="model"' in admin.get("/query/ask_database").data
    assert b'name="model"' not in user.get("/query/ask_database").data
    assert set(web.ICONS) == web.USER_QUERIES
    monkeypatch.setitem(web.REGISTRY, "other", SimpleNamespace(META={"name": "Extra test plugin"}))
    assert b"Extra test plugin" in admin.get("/").data
    assert b"Extra test plugin" not in user.get("/").data
    assert user.get("/query/other").status_code == 403
    for path in ("/select", "/run", "/export"):
        assert submit(user, path, qkey="other").status_code == 403
    for path in ("/query/ask_database", "/export", "/run"):
        assert submit(user, path, qkey="ask_database", model="other").status_code == 403
    assert submit(user, "/query/ask_database", qkey="saved_findings").status_code == 400
    assert submit(user, "/ask/cancel", owner="other").status_code == 400
    assert submit(admin, "/accounts", action="disable", username="author").status_code == 303
    assert user.get("/").location == "/login"
    assert site.accounts.login("author", password, "local") is None
    assert submit(admin, "/accounts", action="enable", username="author").status_code == 303
    assert user.get("/").location == "/login"
    assert sign_in(site, "author", password).get("/").status_code == 200


def test_private_reviews_reports_exports_and_role_changes(site, admin, tmp_path):
    review_store.create_investigation("Existing admin case", "Old material")
    user, password = add_user(site, admin, "alice")
    other, _ = add_user(site, admin, "bob")
    assert b"Old material" in admin.get("/investigations").data
    assert b"Old material" not in user.get("/investigations").data
    source = "investigation_patterns"
    payload = {"pattern_type": "Review example"}
    fid = review_store.stable_finding_id(source, payload)
    case = "/investigations/" + review_store.investigation_key("Personal")
    save = dict(source_module=source, finding_id=fid, investigation_name="Personal",
                finding_json=json.dumps(payload), notes="confidential-note")
    assert submit(user, "/reviews/save", **save).location.startswith(case)
    assert b"confidential-note" in user.get(case).data
    for outsider in (admin, other):
        for suffix in ("", "/report", "/evidence.csv"):
            assert outsider.get(case + suffix).status_code == 404
        assert submit(outsider, f"/reviews/{fid}/ai-brief").status_code == 404
        assert submit(outsider, f"/reviews/{fid}/update", **save).status_code == 400
        assert b"confidential-note" not in outsider.get("/query/saved_findings").data
        assert b"confidential-note" not in submit(outsider, "/export", qkey="saved_findings").data
    assert b"confidential-note" in submit(user, "/export", qkey="saved_findings").data
    assert submit(other, "/reviews/save", **dict(save, notes="another-note")).status_code == 302
    assert b"another-note" not in user.get(case).data

    assert submit(admin, "/accounts", username="alice", action="role", role="Admin").status_code == 303
    assert user.get(case).location == "/login"
    user = sign_in(site, "alice", password)
    assert b"Old material" in user.get("/investigations").data
    stale = token(user)
    assert submit(user, "/investigations/workspace", workspace="personal").status_code == 303
    assert user.post("/reviews/save", data={**save, "csrf_token": stale}).status_code == 403
    assert b"confidential-note" in user.get(case).data
    assert b"Old material" not in user.get("/investigations").data

    # A restored account store must find its workspace. A new store with the
    # same names and numeric account IDs must not inherit private reviews.
    restored = Store(tmp_path / "restored", "cfor")
    site.accounts.snapshot(restored)
    site.app.extensions["accounts"] = restored
    user = sign_in(site, "alice", password)
    submit(user, "/investigations/workspace", workspace="personal")
    assert b"confidential-note" in user.get(case).data
    fresh = Store(tmp_path / "fresh", "cfor")
    fresh.initialize("owner", site.password)
    site.app.extensions["accounts"] = fresh
    new_admin = sign_in(site, "owner", site.password)
    replacement, _ = add_user(site, new_admin, "alice")
    assert replacement.get(case).status_code == 404


def test_shared_password_notice_and_app_specific_sessions(site, admin):
    sibling = Store(site.accounts.path.parent, "irs990")
    sibling.grant("owner", "Admin")
    sibling_sid = sibling.login("owner", site.password, "local")
    assert b"Shared account" in admin.get("/accounts").data
    assert b"every linked app" in admin.get("/password").data
    with admin.session_transaction() as data:
        assert sibling.resolve(data["sid"]) is None
    changed = secrets.token_urlsafe()
    assert submit(admin, "/accounts", action="reset", username="owner",
                  new_password=changed, confirm_password=changed).status_code == 400
    assert submit(admin, "/password", current_password=site.password,
                  new_password=changed, confirm_password=changed).location == "/login"
    assert sibling.resolve(sibling_sid) is None
    assert sibling.login("owner", changed, "local")


def test_user_sql_cannot_read_private_tables_paths_or_model_endpoints(site, admin, monkeypatch):
    from cfor.queries import ask_database as ask
    user, _ = add_user(site, admin, "reader")
    with sqlite3.connect(common.DB_PATH) as db:
        db.executescript("""
            CREATE TABLE source_file_manifest(source_filename TEXT, source_path TEXT);
            INSERT INTO source_file_manifest VALUES ('public-file.csv', 'private-path');
            CREATE TABLE identities(password_hash TEXT);
            INSERT INTO identities VALUES ('private-hash');
        """)
    for field, table in (("source_path", "source_file_manifest"), ("password_hash", "identities"),
                         ("source_filename", "source_file_manifest")):
        response = submit(user, "/query/ask_database", sql_mode="manual",
                          manual_sql=f"SELECT {field} FROM {table} LIMIT 1")
        assert response.status_code == 200
        assert b"private-path" not in response.data and b"private-hash" not in response.data
        assert (b"public-file.csv" in response.data) == (field == "source_filename")
    monkeypatch.setattr(ask, "OLLAMA_MODEL", "default")
    monkeypatch.setattr(ask, "OLLAMA_ENDPOINTS", ["http://private-endpoint.example"])
    monkeypatch.setattr(ask.urllib.request, "urlopen", lambda *a, **kw: (_ for _ in ()).throw(OSError()))
    page = submit(user, "/query/ask_database", sql_mode="generate", question="List committee ids")
    assert b"private-endpoint" not in page.data and b"Ollama" in page.data


def test_stream_stops_after_revocation(site, admin, monkeypatch):
    with admin.session_transaction() as data:
        sid = data["sid"]
    actor = site.accounts.resolve(sid)
    times = iter([0, 0.5, 1.1])
    monkeypatch.setattr(auth, "monotonic", lambda: next(times))
    stream = auth._guard_stream(iter([b"first", b"second"]), site.accounts, actor, sid)
    assert next(stream) == b"first"
    site.accounts.logout(actor)
    assert list(stream) == []
