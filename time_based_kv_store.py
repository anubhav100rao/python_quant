"""
Time-Based Key-Value Store.

    set(key, value, timestamp)
    get(key, timestamp)   -> latest value at or before `timestamp` (else None)

Data structures:
    - dict   -> key -> time series
    - per key, two parallel lists (timestamps, values) kept sorted by timestamp
    - binary search (bisect) for both reads and ordered inserts

Why parallel arrays instead of a list of (timestamp, value) tuples? It is the
memory-optimisation follow-up applied up front: no per-tuple object overhead, and
`bisect` can search the timestamp array directly.

Follow-ups handled:
    - timestamps not sorted : `set` binary-searches the insert position, so
                              out-of-order writes land in the right place; a
                              repeated timestamp overwrites in place.
    - delete at timestamp   : a tombstone marker is written at that timestamp;
                              `get` returns None when the latest entry is a
                              tombstone. Deletion is itself time-travel-aware.
    - memory optimisation   : parallel arrays + `prune` (drop history below a
                              watermark) + `compact` (drop redundant repeats).
    - range queries         : `get_range` slices the sorted array with two
                              binary searches.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from typing import Any, Hashable, Iterator

Key = Hashable
Value = Any

# Internal sentinels (never returned to the caller).
_MISSING = object()   # no value at/before the queried timestamp
_DELETED = object()   # tombstone: the key was explicitly deleted at this time


def _same(a: Value, b: Value) -> bool:
    """Equality that treats tombstones as a distinct singleton value."""
    if a is _DELETED or b is _DELETED:
        return a is b
    return a == b


class _Series:
    """A single key's history: timestamps[i] maps to values[i], sorted by time."""

    __slots__ = ("timestamps", "values")

    def __init__(self) -> None:
        self.timestamps: list[int] = []
        self.values: list[Value] = []

    def set(self, timestamp: int, value: Value) -> None:
        pos = bisect_left(self.timestamps, timestamp)
        if pos < len(self.timestamps) and self.timestamps[pos] == timestamp:
            self.values[pos] = value          # overwrite same-timestamp write
        else:
            self.timestamps.insert(pos, timestamp)  # out-of-order safe
            self.values.insert(pos, value)

    def get(self, timestamp: int) -> Value:
        """Value effective at `timestamp`, or _MISSING / _DELETED."""
        pos = bisect_right(self.timestamps, timestamp)
        return _MISSING if pos == 0 else self.values[pos - 1]

    def range(self, lo: int, hi: int) -> Iterator[tuple[int, Value]]:
        """All (timestamp, value) entries written within [lo, hi]."""
        i = bisect_left(self.timestamps, lo)
        j = bisect_right(self.timestamps, hi)
        for k in range(i, j):
            yield self.timestamps[k], self.values[k]

    def prune(self, before: int) -> int:
        """Drop history strictly older than the value effective at `before`,
        keeping that value queryable. Returns the number of entries removed."""
        pos = bisect_right(self.timestamps, before)
        keep_from = max(0, pos - 1)  # retain the entry active at `before`
        if keep_from == 0:
            return 0
        del self.timestamps[:keep_from]
        del self.values[:keep_from]
        return keep_from

    def compact(self) -> int:
        """Remove redundant entries that don't change the answer to any `get`:
        consecutive repeats of the same value, and a leading tombstone. Returns
        the number of entries removed."""
        if not self.values:
            return 0
        ts_out: list[int] = []
        v_out: list[Value] = []
        for ts, value in zip(self.timestamps, self.values):
            if v_out and _same(value, v_out[-1]):
                continue
            ts_out.append(ts)
            v_out.append(value)
        if v_out and v_out[0] is _DELETED:  # deleting before any value is a no-op
            ts_out.pop(0)
            v_out.pop(0)
        removed = len(self.timestamps) - len(ts_out)
        self.timestamps, self.values = ts_out, v_out
        return removed

    def __len__(self) -> int:
        return len(self.timestamps)


class TimeMap:
    def __init__(self) -> None:
        self._store: dict[Key, _Series] = {}

    def set(self, key: Key, value: Value, timestamp: int) -> None:
        self._store.setdefault(key, _Series()).set(timestamp, value)

    def get(self, key: Key, timestamp: int) -> Value | None:
        series = self._store.get(key)
        if series is None:
            return None
        value = series.get(timestamp)
        return None if value is _MISSING or value is _DELETED else value

    def delete(self, key: Key, timestamp: int) -> None:
        """Mark the key deleted as of `timestamp`. Reads before that time still
        see the prior value; reads at/after see None until the next `set`."""
        self._store.setdefault(key, _Series()).set(timestamp, _DELETED)

    def get_range(self, key: Key, lo: int, hi: int) -> list[tuple[int, Value]]:
        """Writes within [lo, hi], tombstones excluded."""
        series = self._store.get(key)
        if series is None:
            return []
        return [(ts, v) for ts, v in series.range(lo, hi) if v is not _DELETED]

    def prune(self, key: Key, before: int) -> int:
        series = self._store.get(key)
        return series.prune(before) if series else 0

    def compact(self, key: Key) -> int:
        series = self._store.get(key)
        return series.compact() if series else 0

    def size(self, key: Key) -> int:
        """Number of stored entries for a key (for measuring memory use)."""
        series = self._store.get(key)
        return len(series) if series else 0


if __name__ == "__main__":
    tm = TimeMap()

    # Basic latest-at-or-before semantics.
    tm.set("a", "v1", 1)
    tm.set("a", "v2", 4)
    print("get a@0 ->", tm.get("a", 0))   # None (nothing yet)
    print("get a@1 ->", tm.get("a", 1))   # v1
    print("get a@3 ->", tm.get("a", 3))   # v1 (latest <= 3)
    print("get a@5 ->", tm.get("a", 5))   # v2

    # Follow-up: out-of-order writes still resolve correctly.
    tm.set("a", "v_late", 2)
    print("get a@3 after out-of-order set@2 ->", tm.get("a", 3))  # v_late

    # Follow-up: delete at a timestamp (time-travel aware).
    tm.set("b", "x", 10)
    tm.set("b", "y", 20)
    tm.delete("b", 25)
    tm.set("b", "z", 30)
    print("\nget b@22 ->", tm.get("b", 22))  # y
    print("get b@27 ->", tm.get("b", 27))     # None (deleted)
    print("get b@31 ->", tm.get("b", 31))     # z (re-added after delete)

    # Follow-up: range queries.
    for t, v in [(1, "p"), (3, "q"), (5, "r"), (7, "s")]:
        tm.set("c", v, t)
    print("\nrange c[3,6] ->", tm.get_range("c", 3, 6))  # [(3,q),(5,r)]

    # Follow-up: memory optimisation.
    for t in range(100):
        tm.set("d", "same", t)            # 100 redundant writes
    tm.set("d", "changed", 100)
    print("\nd entries before compact:", tm.size("d"))
    removed = tm.compact("d")
    print(f"compact removed {removed}; d entries now:", tm.size("d"))
    print("get d@50 still ->", tm.get("d", 50))  # same (answer unchanged)

    pruned = tm.prune("c", 5)             # drop history below the value active at 5
    print(f"\nprune c before 5 removed {pruned}; c entries now:", tm.size("c"))
    print("get c@5 after prune ->", tm.get("c", 5))  # r (value active at 5 retained)
    print("get c@4 after prune ->", tm.get("c", 4))  # None (pruned history below 5)
