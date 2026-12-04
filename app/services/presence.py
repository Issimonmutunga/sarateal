"""Anonymous "people here now" counter.

Each open browser tab makes up a random id and pings every ~45 seconds while
visible. The server only remembers id -> last-seen time, in memory, for a
short window. No IP, account, page or device detail is stored, and ids are
meaningless outside this counter. Counts are approximate by design.

People who choose to appear on the map also send a coarse grid cell, worked
out on their own device (see CELL_* below). The server never receives a
coordinate: only "this tab is somewhere in this square". It hands back
counts per square, never who is in which one, and squares with too few
people are merged into a larger square before anything is sent.
"""

from __future__ import annotations

import re
import threading
import time

ACTIVE_WINDOW_SECONDS = 90
MAX_TRACKED = 100_000

_ID = re.compile(r"^[A-Za-z0-9_-]{16,64}$")

# Map cells are Web-Mercator tiles named by quadkey: one digit (0-3) per zoom
# level, so a cell's parent is the same string with the last digit removed and
# each step up is four times the area. A device may report any level between
# the two below: about 5 km across at the finest, about 150 km at the coarsest.
CELL_FINE_ZOOM = 13
CELL_COARSE_ZOOM = 8
# A cell is only shown with its count when at least this many people are in it.
CELL_MIN_PEOPLE = 5
MAX_CELLS_RETURNED = 2_000
# Everyone is handed the same snapshot for this long, so one person arriving
# or moving cannot be picked out by watching counts change second by second.
CELLS_SNAPSHOT_SECONDS = 30

_CELL = re.compile(rf"^[0-3]{{{CELL_COARSE_ZOOM},{CELL_FINE_ZOOM}}}$")


def roll_up(
    counts: dict[str, int],
    *,
    min_people: int = CELL_MIN_PEOPLE,
    coarse_zoom: int = CELL_COARSE_ZOOM,
) -> dict[str, int]:
    """Merge sparse cells upward until every published cell holds `min_people`.

    Works from the finest level up, one family (the children of one parent)
    at a time. If every occupied child reaches the floor, the children are
    published. If any does not, the whole family is merged into the parent:
    publishing the dense siblings beside a merged parent would let anyone
    subtract them and recover the sparse one. At the coarsest level a cell
    still under the floor is published with a count of 0, meaning "a few
    people somewhere in this region", so a quiet area never shows a number.
    """

    by_zoom: dict[int, dict[str, int]] = {}

    for cell, count in counts.items():
        if count > 0:
            level = by_zoom.setdefault(len(cell), {})
            level[cell] = level.get(cell, 0) + count

    published: dict[str, int] = {}

    for zoom in range(max(by_zoom, default=coarse_zoom), coarse_zoom, -1):
        families: dict[str, list[tuple[str, int]]] = {}

        for cell, count in by_zoom.get(zoom, {}).items():
            families.setdefault(cell[:-1], []).append((cell, count))

        for parent, children in families.items():
            if all(count >= min_people for _, count in children):
                published.update(children)
            else:
                above = by_zoom.setdefault(zoom - 1, {})
                above[parent] = above.get(parent, 0) + sum(count for _, count in children)

    for cell, count in by_zoom.get(coarse_zoom, {}).items():
        published[cell] = count if count >= min_people else 0

    return published


class PresenceCounter:
    def __init__(self, window_seconds: float = ACTIVE_WINDOW_SECONDS) -> None:
        self.window = window_seconds
        self._seen: dict[str, float] = {}
        self._cell: dict[str, str] = {}
        self._cells_cache: tuple[float, list[tuple[str, int]]] | None = None
        self._lock = threading.Lock()

    @staticmethod
    def valid_id(value: object) -> bool:
        return isinstance(value, str) and bool(_ID.match(value))

    @staticmethod
    def valid_cell(value: object) -> bool:
        return isinstance(value, str) and bool(_CELL.match(value))

    def ping(self, visitor_id: str, *, cell: str | None = None, now: float | None = None) -> int:
        """Record a visit. `cell` is the visitor's map square, or None to be
        counted without appearing on the map (which also removes them from it)."""

        current = time.monotonic() if now is None else now

        with self._lock:
            self._prune(current)

            if visitor_id in self._seen or len(self._seen) < MAX_TRACKED:
                self._seen[visitor_id] = current

                if cell is None:
                    self._cell.pop(visitor_id, None)
                else:
                    self._cell[visitor_id] = cell

            return len(self._seen)

    def leave(self, visitor_id: str) -> None:
        with self._lock:
            self._seen.pop(visitor_id, None)
            self._cell.pop(visitor_id, None)

    def cells(self, *, now: float | None = None) -> list[tuple[str, int]]:
        """People per map square, after sparse squares are merged upward."""

        current = time.monotonic() if now is None else now

        with self._lock:
            cached = self._cells_cache

            if now is None and cached is not None and current - cached[0] < CELLS_SNAPSHOT_SECONDS:
                return cached[1]

            self._prune(current)
            counts: dict[str, int] = {}

            for cell in self._cell.values():
                counts[cell] = counts.get(cell, 0) + 1

            merged = sorted(roll_up(counts).items(), key=lambda item: (-item[1], item[0]))[:MAX_CELLS_RETURNED]

            if now is None:
                self._cells_cache = (current, merged)

            return merged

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
            self._cell.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._seen.clear()
            self._cell.clear()
            self._cells_cache = None


presence = PresenceCounter()
