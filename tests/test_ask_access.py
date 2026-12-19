"""Ask must enforce the state established by CFOR's request guard."""
import sqlite3
from contextlib import closing, nullcontext
from threading import Event
from types import SimpleNamespace

import pytest
from flask import Flask

from cfor.access import web as access
from cfor.queries import _ask_runs as runs
from cfor.queries import ask_database as ask


@pytest.fixture
def browser(monkeypatch):
    state = SimpleNamespace(id="first", active=True)
    monkeypatch.setattr(access, "state_id", lambda: state.id)
    monkeypatch.setattr(access, "still_active", lambda: state.active)
    monkeypatch.setattr(runs, "release", lambda: "synthetic")
    with Flask(__name__).test_request_context():
        yield state
    runs.invalidate("first")
    runs.invalidate("second")


def save():
    answer = SimpleNamespace(headers=["example"], rows=[("private",)])
    with runs.running(None):
        return runs.remember(answer, runs.release())


def test_only_matching_state_can_resume_export_or_cancel(browser):
    token = save()
    assert ask.export_rows({"run_id": token}) == [("private",)]
    with runs.running("same-name"):
        browser.id = "second"
        assert not runs.cancel("same-name")
        with pytest.raises(ValueError, match="no longer available"):
            ask.export_rows({"run_id": token})
        with pytest.raises(ValueError, match="no longer available"):
            ask.run({"question": "What about 2025?", "continue": "1", "context": token})
        with pytest.raises(ValueError, match="Search cancelled"), runs.running("same-name"):
            assert runs.cancel("same-name")
        browser.id = "first"
        assert runs.lookup(token).headers == ["example"]


def test_export_preview_cache_obeys_state_changes(browser, monkeypatch):
    def result(*args, **kwargs):
        return ["sample"], [(browser.id,)]

    monkeypatch.setattr(ask, "_validated_run", result)
    form = {"sql_mode": "manual", "manual_sql": "SELECT 1"}
    assert ask.run(form)[1] == [("first",)]
    browser.id = "second"
    assert ask.export_rows(form) == [("second",)]


def test_invalidation_stops_jobs_without_client_ids_and_forgets_only_old_results(browser):
    token = save()
    with pytest.raises(ValueError, match="Search cancelled"), runs.running(None):
        browser.id = "second"
        other = save()
        runs.invalidate("first")
        assert runs.lookup(other).rows == [("private",)]
        browser.id = "first"
        with pytest.raises(ValueError, match="no longer available"):
            runs.lookup(token)


def test_invalidation_during_publication_cannot_repopulate_cache(browser, monkeypatch):
    def rotate():
        runs.invalidate(browser.id)
        return "synthetic"

    with pytest.raises(ValueError, match="Search cancelled"), runs.running(None):
        monkeypatch.setattr(runs, "release", rotate)
        runs.remember("sensitive", "synthetic")
    assert all(entry[2] != browser.id for entry in runs._answers.values())


@pytest.mark.parametrize("outage", [False, True])
def test_sql_progress_stops_on_loss_of_authorization(browser, monkeypatch, outage):
    token = save()

    def recheck():
        if outage:
            raise OSError("unavailable")
        return False

    monkeypatch.setattr(access, "still_active", recheck)
    monkeypatch.setattr(runs, "RECHECK_SECONDS", 0)
    with pytest.raises(ValueError, match="Search cancelled"), runs.running(None):
        with closing(sqlite3.connect(":memory:")) as db:
            db.set_progress_handler(runs.stopped, 1)
            with pytest.raises(sqlite3.OperationalError, match="interrupted"):
                db.execute("SELECT 1")
    with pytest.raises(ValueError, match="no longer available"):
        runs.lookup(token)


@pytest.mark.parametrize("brief", [False, True])
def test_revocation_interrupts_pending_model_response(browser, monkeypatch, brief):
    finish = Event()

    def wait_for_response(*args, **kwargs):
        browser.active = False
        finish.wait(3)
        raise TimeoutError()

    monkeypatch.setattr(runs, "RECHECK_SECONDS", 0)
    monkeypatch.setattr(ask.urllib.request, "urlopen", wait_for_response)
    monkeypatch.setattr(ask, "OLLAMA_ENDPOINTS", ["http://fixture.invalid/api/chat"])
    try:
        with pytest.raises(ValueError, match="Search cancelled"):
            with nullcontext() if brief else runs.running("ask"):
                ask._call_messages([], "fixture")
    finally:
        finish.set()
