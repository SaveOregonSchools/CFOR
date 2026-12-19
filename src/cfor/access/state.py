"""Single-worker UI state. A browser handle never supplies an identity or a grant."""
import secrets
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from time import monotonic

from cfor.queries import _ask_runs

LIFETIME = 12 * 3600


@dataclass(frozen=True)
class State:
    identity: object  # UserMgr SessionIdentity, or None for standalone
    base: Path
    personal: Path | None
    selected: Path
    expires: float


class States:
    """Bound memory and reject replay of a cookie issued before a workspace change."""

    def __init__(self):
        self._lock = Lock()
        self._states = OrderedDict()

    def get(self, key):
        with self._lock:
            item = self._states.get(key)
            if item and item.expires > monotonic():
                return item
        if item:
            self.discard(key)
        return None

    def discard(self, key):
        with self._lock:
            removed = self._states.pop(key, None)
        if removed:
            _ask_runs.invalidate(key)
        return removed is not None

    def start(self, identity, base, personal, selected):
        key = secrets.token_urlsafe(32)
        item = State(identity, base, personal, selected, monotonic() + LIFETIME)
        evicted = []
        with self._lock:
            self._states[key] = item
            while len(self._states) > 4096 or next(iter(self._states.values())).expires <= monotonic():
                evicted.append(self._states.popitem(last=False)[0])
        for old in evicted:
            _ask_runs.invalidate(old)
        return key, item
