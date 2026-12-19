"""Isolate all test requests from installed data, credentials and configuration."""
import os

import pytest
from flask.testing import FlaskClient

os.environ["PYTHON_DOTENV_DISABLED"] = "1"


@pytest.fixture(autouse=True)
def private_paths(tmp_path, monkeypatch):
    from cfor import common

    monkeypatch.delenv("CFOR_PROVISION_SOCKET", raising=False)
    monkeypatch.delenv("CFOR_ORIGIN", raising=False)
    monkeypatch.setattr(common, "DB_PATH", tmp_path / "campaign.db")
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(tmp_path / "reviews.db"))


@pytest.fixture
def web(tmp_path, monkeypatch):
    """Use an explicitly unrestricted, disposable standalone installation."""
    from cfor import web
    from cfor.migrate import initialize_standalone

    base = tmp_path / "standalone" / "reviews.db"
    initialize_standalone(base)
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(base))
    monkeypatch.setenv("CFOR_ACCESS_MODE", "standalone")

    class LocalClient(FlaskClient):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            assert self.get("/investigations").status_code == 200

        def post(self, *args, data=None, **kwargs):
            with self.session_transaction() as session:
                form = {"csrf_token": session["csrf"], **(data or {})}
            return super().post(*args, data=form, **kwargs)

    instance = web.create_app()
    instance.test_client_class = LocalClient
    monkeypatch.setattr(web, "app", instance, raising=False)
    return web
