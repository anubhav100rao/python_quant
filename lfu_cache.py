"""
LFU Cache — O(1) get / put with least-frequently-used eviction.

    get(key)        -> value, and increments the key's use frequency
    put(key, value) -> insert/update; when full, evict the least-frequently-used
                       key, breaking ties by least-recently-used.

Data structures (all operations O(1)):
    - dict: key -> node                  (node holds value + current frequency)
    - dict: frequency -> OrderedDict     (one bucket per frequency; the
                                          OrderedDict preserves recency order, so
                                          the *oldest* entry in a bucket is the
                                          LRU within that frequency)
    - min_freq tracker                   (the frequency of the next victim, so
                                          eviction never scans for the minimum)

Why an OrderedDict per frequency? It is a hash map fused with a linked list:
move/delete a known key in O(1), and popitem(last=False) removes the oldest in
O(1). That single structure gives both frequency grouping and recency ordering.

Follow-ups handled:
    - tie-break by recency   : within min_freq, popitem(last=False) evicts the
                               least-recently-used of the least-frequently-used.
    - update frequency on get: get() promotes the node to the next bucket.
    - capacity zero          : put() is a no-op, get() always misses.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any, Hashable

Key = Hashable
Value = Any
_MISS = object()  # sentinel so a stored None is distinguishable from a miss


class _Node:
    __slots__ = ("key", "value", "freq")

    def __init__(self, key: Key, value: Value, freq: int = 1) -> None:
        self.key = key
        self.value = value
        self.freq = freq


class LFUCache:
    def __init__(self, capacity: int) -> None:
        if capacity < 0:
            raise ValueError("capacity must be non-negative")
        self._capacity = capacity
        self._map: dict[Key, _Node] = {}
        # frequency -> OrderedDict[key -> node], oldest entry first (LRU side).
        self._freq: dict[int, "OrderedDict[Key, _Node]"] = {}
        self._min_freq = 0

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    def get(self, key: Key, default: Value = None) -> Value:
        node = self._map.get(key)
        if node is None:
            return default
        self._touch(node)  # using a key raises its frequency
        return node.value

    def put(self, key: Key, value: Value) -> None:
        if self._capacity == 0:
            return  # a zero-capacity cache stores nothing

        node = self._map.get(key)
        if node is not None:
            node.value = value
            self._touch(node)
            return

        if len(self._map) >= self._capacity:
            self._evict()

        node = _Node(key, value, freq=1)
        self._map[key] = node
        self._freq.setdefault(1, OrderedDict())[key] = node
        self._min_freq = 1  # the brand-new key is now the least frequent

    # Read-only conveniences -------------------------------------------- #
    def __len__(self) -> int:
        return len(self._map)

    def __contains__(self, key: Key) -> bool:
        return key in self._map

    def peek(self, key: Key) -> Value:
        """Value without affecting frequency (for tests/inspection)."""
        node = self._map.get(key)
        return _MISS if node is None else node.value

    def freq_of(self, key: Key) -> int | None:
        node = self._map.get(key)
        return node.freq if node else None

    # ------------------------------------------------------------------ #
    # Internals (each O(1))
    # ------------------------------------------------------------------ #
    def _touch(self, node: _Node) -> None:
        """Move a node from its current frequency bucket to the next one up."""
        freq = node.freq
        bucket = self._freq[freq]
        del bucket[node.key]
        if not bucket:
            del self._freq[freq]
            if self._min_freq == freq:
                self._min_freq += 1  # the emptied bucket was the minimum

        node.freq += 1
        self._freq.setdefault(node.freq, OrderedDict())[node.key] = node

    def _evict(self) -> None:
        """Remove the least-frequently-used key; ties broken by recency (LRU)."""
        bucket = self._freq[self._min_freq]
        key, _ = bucket.popitem(last=False)  # oldest in the lowest-frequency bucket
        if not bucket:
            del self._freq[self._min_freq]
        del self._map[key]


if __name__ == "__main__":
    # LeetCode 460 walkthrough (capacity 2).
    cache = LFUCache(capacity=2)
    cache.put(1, 1)
    cache.put(2, 2)
    print("get 1 ->", cache.get(1))   # 1   (freq: 1->2, 2->1)
    cache.put(3, 3)                    # evict key 2 (least frequent)
    print("get 2 ->", cache.get(2))    # None (evicted)
    print("get 3 ->", cache.get(3))    # 3   (freq: 1->2, 3->2)
    cache.put(4, 4)                    # tie at freq 2 -> evict LRU, which is key 1
    print("get 1 ->", cache.get(1))    # None (evicted)
    print("get 3 ->", cache.get(3))    # 3
    print("get 4 ->", cache.get(4))    # 4

    # Follow-up: tie-break by recency within the same frequency.
    print("\n--- recency tie-break ---")
    c = LFUCache(capacity=3)
    for k in (1, 2, 3):
        c.put(k, k)            # all at freq 1
    c.get(1)                    # 1 -> freq 2; 2 and 3 remain at freq 1
    c.put(4, 4)                 # min_freq is 1; among {2,3}, 2 is LRU -> evict 2
    print("2 evicted?", 2 not in c, "| 3 kept?", 3 in c, "| freq(1)=", c.freq_of(1))

    # Follow-up: capacity zero.
    print("\n--- capacity zero ---")
    z = LFUCache(capacity=0)
    z.put(1, 1)
    print("len ->", len(z), "| get 1 ->", z.get(1))  # 0 | None
