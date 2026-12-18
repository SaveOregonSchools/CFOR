"""Cooperative Ask deadlines and bounded, browser-owned Research answers."""

from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from secrets import token_urlsafe
from threading import Event, Lock
from time import monotonic

from flask import has_request_context, session

from cfor.common import current_db_path


TIMEOUT = 90
MAX_ROWS = 500
MAX_BYTES = 8 * 1024 * 1024
TTL = 1800
_answers = OrderedDict()
_jobs = {}
_lock = Lock()
_current = ContextVar("ask_job", default=None)


def owner():
    return session.setdefault("ask_owner", token_urlsafe(24)) if has_request_context() else None


def release():
    path = Path(current_db_path())
    stat = path.stat()
    return str(path.resolve()), stat.st_size, stat.st_mtime_ns, stat.st_ino


@dataclass
class Job:
    deadline: float
    cancelled: Event


def stopped():
    job = _current.get()
    return bool(job and (job.cancelled.is_set() or monotonic() >= job.deadline))


def check():
    job = _current.get()
    if job and job.cancelled.is_set():
        raise ValueError("Search cancelled. No answer was saved.")
    if job and monotonic() >= job.deadline:
        raise ValueError("Ask timed out. Try a smaller date range or a specific filer.")


def remaining(seconds):
    check()
    job = _current.get()
    return max(0.01, min(seconds, job.deadline - monotonic())) if job else seconds


@contextmanager
def running(job_id):
    key = (owner(), job_id) if job_id and has_request_context() else None
    job = Job(monotonic() + TIMEOUT, Event())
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
    with _lock:
        job = _jobs.get((owner(), job_id))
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
    check()
    if release() != stamp:
        raise ValueError("The database changed during this search. Run it again.")
    size = len(repr(answer).encode())
    if size > MAX_BYTES:
        raise ValueError("Result too large. Try a smaller selection.")
    token = token_urlsafe(24)
    with _lock:
        _answers[token] = (monotonic(), size, owner(), stamp, answer)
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
