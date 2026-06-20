"""
Expiring Order / TTL Cache.

    ADD     id value expiry_time      add/overwrite a record that expires at expiry_time
    GET     id current_time           value if still live at current_time, else None
    DELETE  id                         remove immediately
    CLEANUP current_time              evict everything expired at/by current_time

Data structures:
    - dict      -> id -> record (value, expiry, version) : O(1) GET / DELETE
    - min-heap  -> (expiry, version, id)                 : find soonest-to-expire
    - lazy deletion : a heap entry is never edited in place. DELETE / overwrite /
      expiry-update just leave the old entry behind; it is recognised as *stale*
      (its version no longer matches the record) and discarded when popped.

The record's `version` is the linchpin: it lets a heap entry be validated in O(1)
without ever searching or mutating the heap.

Follow-ups handled:
    - update expiry        : bump the record's version + push a fresh heap entry;
                             the old entry becomes stale automatically.
    - delete before expiry : DELETE removes from the dict; the heap entry is left
                             to be reaped lazily.
    - cleanup efficiently  : CLEANUP only pops the front of the heap while it is
                             expired — O(k log n) for k evictions, not O(n).
    - many stale entries   : when the heap grows too large relative to live
                             records, it is rebuilt from the dict (amortised O(1)
                             extra per op), bounding memory.
"""

from __future__ import annotations

import heapq
import itertools
from dataclasses import dataclass
from typing import Any, Hashable

Key = Hashable
Value = Any


@dataclass(slots=True)
class _Record:
    value: Value
    expiry: float
    version: int  # unique per (re)write; stale heap entries carry an older one


class TTLCache:
    def __init__(self, compact_factor: float = 2.0, min_heap: int = 16) -> None:
        self._data: dict[Key, _Record] = {}
        # Min-heap of (expiry, version, id). May contain stale entries.
        self._heap: list[tuple[float, int, Key]] = []
        self._version = itertools.count()
        # Rebuild the heap once it exceeds compact_factor x live records.
        self._compact_factor = compact_factor
        self._min_heap = min_heap

    # ------------------------------------------------------------------ #
    # Commands
    # ------------------------------------------------------------------ #
    def add(self, key: Key, value: Value, expiry_time: float) -> None:
        """Insert or overwrite. Any prior heap entry for this id is orphaned and
        will be reaped lazily."""
        version = next(self._version)
        self._data[key] = _Record(value, expiry_time, version)
        heapq.heappush(self._heap, (expiry_time, version, key))
        self._maybe_compact()

    def get(self, key: Key, current_time: float) -> Value | None:
        record = self._data.get(key)
        if record is None:
            return None
        if current_time >= record.expiry:  # expired: drop it lazily on read
            del self._data[key]
            self._maybe_compact()
            return None
        return record.value

    def delete(self, key: Key) -> bool:
        """Remove before expiry. Returns True if the key was present."""
        if self._data.pop(key, None) is None:
            return False
        self._maybe_compact()  # heap entry is now stale; may trigger a rebuild
        return True

    def update_expiry(self, key: Key, new_expiry: float, current_time: float) -> bool:
        """Re-arm a live record's TTL. The old heap entry becomes stale."""
        record = self._data.get(key)
        if record is None or current_time >= record.expiry:
            return False
        record.version = next(self._version)
        record.expiry = new_expiry
        heapq.heappush(self._heap, (new_expiry, record.version, key))
        self._maybe_compact()
        return True

    def cleanup(self, current_time: float) -> int:
        """Evict all records expired at/by `current_time`. Only touches the
        expired front of the heap, so it is cheap when little has expired."""
        removed = 0
        while self._heap and self._heap[0][0] <= current_time:
            expiry, version, key = heapq.heappop(self._heap)
            record = self._data.get(key)
            if record is None or record.version != version:
                continue  # stale entry (deleted / overwritten / re-armed): skip
            # version matches, and expiry <= current_time, so it is genuinely due.
            del self._data[key]
            removed += 1
        return removed

    # Read-only views ---------------------------------------------------- #
    def __len__(self) -> int:
        return len(self._data)

    def heap_size(self) -> int:
        return len(self._heap)

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #
    def _maybe_compact(self) -> None:
        """Bound stale-entry buildup: if the heap has grown well past the number
        of live records, rebuild it from the dict."""
        if (
            len(self._heap) > self._min_heap
            and len(self._heap) > self._compact_factor * max(1, len(self._data))
        ):
            self._heap = [(rec.expiry, rec.version, key) for key, rec in self._data.items()]
            heapq.heapify(self._heap)


if __name__ == "__main__":
    cache = TTLCache()

    # Basic add / get with expiry.
    cache.add("a", "alpha", expiry_time=5)
    cache.add("b", "beta", expiry_time=10)
    print("get a@3 ->", cache.get("a", 3))    # alpha (live)
    print("get a@5 ->", cache.get("a", 5))     # None (expired, lazily dropped)
    print("live records:", len(cache))          # b only

    # Follow-up: update expiry (re-arm TTL).
    cache.add("b", "beta", expiry_time=10)      # ensure present
    print("\nupdate b expiry to 20:", cache.update_expiry("b", 20, current_time=8))
    print("get b@15 ->", cache.get("b", 15))    # beta (now lives until 20)

    # Follow-up: delete before expiry.
    print("\ndelete b:", cache.delete("b"))
    print("get b@16 ->", cache.get("b", 16))    # None

    # CLEANUP: evict a batch of expired records efficiently.
    for i in range(5):
        cache.add(f"k{i}", i, expiry_time=10 + i)   # expire at 10..14
    cache.add("survivor", "x", expiry_time=100)
    print("\nbefore cleanup -> live:", len(cache), "heap:", cache.heap_size())
    print("cleanup@12 removed:", cache.cleanup(12))  # k0,k1,k2
    print("after cleanup  -> live:", len(cache), "heap:", cache.heap_size())

    # Follow-up: many stale heap entries -> automatic rebuild keeps the heap small.
    big = TTLCache()
    big.add("hot", 0, expiry_time=1_000_000)
    for n in range(1, 200):
        big.update_expiry("hot", 1_000_000 + n, current_time=0)  # 199 stale entries
    print("\nafter 200 re-arms -> live:", len(big), "heap:", big.heap_size())
    print("get hot@5 ->", big.get("hot", 5))
