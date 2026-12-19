"""Cooperative Ask deadlines and results private to one authorized workspace."""

from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from secrets import token_urlsafe
from threading import Event, Lock
from time import monotonic

from flask import has_request_context

from cfor.common import current_db_path

TIMEOUT = 90
MAX_ROWS = 500
MAX_BYTES = 8 * 1024 * 1024
TTL = 1800
RECHECK_SECONDS = 1
_answers = OrderedDict()
_jobs = {}
_lock = Lock()
_current = ContextVar("ask_job", default=None)


def owner():
    if not has_request_context():
        return None  # Offline research never saves or reuses browser answers.
    from cfor.access import web as access

    state = access.state_id()
    if not state:
        raise ValueError("Reload this page before searching.")
    return state


def invalidate(state_id):
    """Forget results and stop outstanding work, including jobs with no client ID."""
    if not state_id:
        return
    with _lock:
        for (state, _), job in _jobs.items():
            if state == state_id:
                job.cancelled.set()
        for token, entry in list(_answers.items()):
            if entry[2] == state_id:
                del _answers[token]


def release():
    path = Path(current_db_path())
    stat = path.stat()
    return str(path.resolve()), stat.st_size, stat.st_mtime_ns, stat.st_ino


@dataclass
class Job:
    deadline: float
    cancelled: Event
    state: str | None
    recheck_at: float


def stopped(*, recheck=False):
    """Also used as SQLite's progress handler. Never authorize under _lock."""
    job = _current.get()
    if not job:
        return False
    now = monotonic()
    if job.cancelled.is_set() or now >= job.deadline:
        return True
    if job.state and (recheck or now >= job.recheck_at):
        from cfor.access import web as access

        try:
            active = access.still_active() and access.state_id() == job.state
        except Exception:
            # An unavailable authorizer must interrupt SQL just like revocation.
            active = False
        if not active:
            invalidate(job.state)
            return True
        job.recheck_at = monotonic() + RECHECK_SECONDS
    return job.cancelled.is_set() or monotonic() >= job.deadline


def check(*, recheck=False):
    job = _current.get()
    if not stopped(recheck=recheck):
        return
    if job.cancelled.is_set():
        raise ValueError("Search cancelled. No answer was saved.")
    raise ValueError("Ask timed out. Try a smaller date range or a specific filer.")


def remaining(seconds):
    check()
    job = _current.get()
    return max(0.01, min(seconds, job.deadline - monotonic())) if job else seconds


@contextmanager
def running(job_id, *, timeout=None):
    state = owner()
    key = (state, job_id or object()) if state else None
    now = monotonic()
    job = Job(now + (TIMEOUT if timeout is None else timeout), Event(), state, now + RECHECK_SECONDS)
    if key:
        with _lock:
            if key in _jobs:
                raise ValueError("This search is already running.")
            _jobs[key] = job
    token = _current.set(job)
    try:
        yield
        check()
    finally:
        _current.reset(token)
        if key:
            with _lock:
                _jobs.pop(key, None)


def cancel(job_id):
    state = owner()
    if not state or not job_id:
        return False
    with _lock:
        job = _jobs.get((state, job_id))
        if job:
            job.cancelled.set()
        return job is not None


def read(cursor):
    headers = [item[0] for item in cursor.description]
    rows, size = [], 0
    while True:
        check()
        batch = cursor.fetchmany(64)
        if not batch:
            return headers, rows
        size += sum(len(repr(row).encode()) for row in batch)
        if size > MAX_BYTES or len(rows) + len(batch) > MAX_ROWS:
            raise ValueError("Result too large. Reduce the row count or select fewer columns.")
        rows.extend(batch)


def remember(answer, stamp):
    job = _current.get()
    if not job or not job.state:
        raise ValueError("Only an active browser search can save an answer.")
    check(recheck=True)
    if release() != stamp:
        raise ValueError("The database changed during this search. Run it again.")
    size = len(repr(answer).encode())
    if size > MAX_BYTES:
        raise ValueError("Result too large. Try a smaller selection.")
    token = token_urlsafe(24)
    with _lock:
        # Invalidation can race the check or size calculation above.
        if job.cancelled.is_set():
            raise ValueError("Search cancelled. No answer was saved.")
        _answers[token] = (monotonic(), size, job.state, stamp, answer)
        while (len(_answers) > 64 or sum(item[1] for item in _answers.values()) > 48 * 1024 * 1024
               or next(iter(_answers.values()))[0] < monotonic() - TTL):
            _answers.popitem(last=False)
    return token


def lookup(token):
    with _lock:
        entry = _answers.get(token)
    if (not entry or entry[0] < monotonic() - TTL or entry[2] != owner()
            or entry[3] != release()):
        raise ValueError("The saved answer is no longer available in this session. Run the search again.")
    return entry[4]


def in_search():
    return _current.get() is not None
