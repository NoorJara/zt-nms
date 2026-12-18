"""Sign-in attempts throttled by source, in memory (the web runs as one process).

The account lock alone let anyone keep a known user out; here the source that fails is the one that
waits. The same answer is given whether the user exists or not.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable

WINDOW_S = 300.0
PAIR_MAX = 5  # failures of one source on one user inside the window
SOURCE_MAX = 30  # failures of one source on any user inside the window
MAX_KEYS = 10_000
AUDIT_PER_MINUTE = 60  # failed sign-ins written to the audit log, which keeps them for long


class LoginGuard:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.failures: dict[tuple[str, str], deque[float]] = {}
        self.audited: deque[float] = deque()

    def _recent(self, key: tuple[str, str]) -> int:
        times = self.failures.get(key)
        if times is None:
            return 0
        limit = self.clock() - WINDOW_S
        while times and times[0] < limit:
            times.popleft()
        if not times:
            del self.failures[key]
        return len(times)

    def _keys(self, username: str, source: str) -> tuple[tuple[str, str], tuple[str, str]]:
        return (source, username.strip().lower()[:64]), (source, "")

    def blocked(self, username: str, source: str) -> bool:
        pair, anyone = self._keys(username, source)
        return self._recent(pair) >= PAIR_MAX or self._recent(anyone) >= SOURCE_MAX

    def unsuspected(self, source: str) -> bool:
        return self._recent((source, "")) == 0

    def failed(self, username: str, source: str) -> None:
        """Counted BEFORE checking the password (``succeeded`` takes it back): otherwise many
        parallel attempts would all pass the check before any of them counted."""
        for key in self._keys(username, source):
            if key not in self.failures and len(self.failures) >= MAX_KEYS:
                self.failures.pop(next(iter(self.failures)))  # the oldest key goes
            self.failures.setdefault(key, deque(maxlen=SOURCE_MAX)).append(self.clock())

    def succeeded(self, username: str, source: str) -> None:
        """Take back the attempt counted by ``failed`` before the password was checked."""
        pair, anyone = self._keys(username, source)
        self.failures.pop(pair, None)
        if times := self.failures.get(anyone):
            times.pop()
            if not times:
                del self.failures[anyone]

    def may_audit(self) -> bool:
        limit = self.clock() - 60
        while self.audited and self.audited[0] < limit:
            self.audited.popleft()
        if len(self.audited) >= AUDIT_PER_MINUTE:
            return False
        self.audited.append(self.clock())
        return True
