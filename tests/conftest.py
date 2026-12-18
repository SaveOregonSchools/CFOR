"""Opt-in login for tests that exercise the research console."""
import secrets

import pytest
from flask.testing import FlaskClient

from cfor.access.store import Store


@pytest.fixture
def web(tmp_path, monkeypatch):
    """Sign each browser in separately against this test's disposable store."""
    directory = tmp_path / "accounts"
    monkeypatch.setenv("CFOR_AUTH_DIR", str(directory))
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(tmp_path / "review" / "reviews.db"))
    monkeypatch.setenv("CFOR_SECRET_KEY", secrets.token_urlsafe(32))
    from cfor import web

    accounts = Store(directory, "cfor")
    password = secrets.token_urlsafe(32)
    accounts.initialize("researcher", password)
    monkeypatch.setitem(web.app.extensions, "accounts", accounts)
    monkeypatch.setitem(web.app.config, "SESSION_COOKIE_SECURE", False)
    monkeypatch.setitem(web.app.config, "PREFERRED_URL_SCHEME", "http")

    class SignedInClient(FlaskClient):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            page = self.get("/login")
            assert page.status_code == 200 and b'name="csrf_token"' in page.data
            response = self.post("/login", data={"username": "researcher", "password": password})
            assert response.status_code == 303

        def post(self, *args, data=None, **kwargs):
            with self.session_transaction() as session:
                form = {"csrf_token": session["csrf"], **(data or {})}
            return super().post(*args, data=form, **kwargs)

    monkeypatch.setattr(web.app, "test_client_class", SignedInClient)
    return web
