"""Anonymous "people here now" counter.

Each open browser tab makes up a random id and pings every ~45 seconds while
visible. The server only remembers id -> last-seen time, in memory, for a
short window. No IP, account, page or device detail is stored, and ids are
meaningless outside this counter. Counts are approximate by design.
"""

from __future__ import annotations

import re
import threading
import time

ACTIVE_WINDOW_SECONDS = 90
MAX_TRACKED = 100_000

_ID = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


class PresenceCounter:
    def __init__(self, window_seconds: float = ACTIVE_WINDOW_SECONDS) -> None:
        self.window = window_seconds
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()

    @staticmethod
    def valid_id(value: object) -> bool:
        return isinstance(value, str) and bool(_ID.match(value))

    def ping(self, visitor_id: str, *, now: float | None = None) -> int:
        current = time.monotonic() if now is None else now

        with self._lock:
            self._prune(current)

            if visitor_id in self._seen or len(self._seen) < MAX_TRACKED:
                self._seen[visitor_id] = current

            return len(self._seen)

    def leave(self, visitor_id: str) -> None:
        with self._lock:
            self._seen.pop(visitor_id, None)

    def active(self, *, now: float | None = None) -> int:
        current = time.monotonic() if now is None else now

        with self._lock:
            self._prune(current)
            return len(self._seen)

    def _prune(self, current: float) -> None:
        cutoff = current - self.window
        stale = [key for key, seen in self._seen.items() if seen < cutoff]

        for key in stale:
            del self._seen[key]

    def reset(self) -> None:
        with self._lock:
            self._seen.clear()


presence = PresenceCounter()
