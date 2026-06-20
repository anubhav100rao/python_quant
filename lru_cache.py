"""
LRU Cache — O(1) get / put with least-recently-used eviction.

    get(key)        -> value, and marks the key most-recently-used
    put(key, value) -> insert/update; evict the LRU key if over capacity

Two implementations, because the follow-ups ask for both:

    LRUCache            : manual dict + doubly linked list (the canonical answer)
    OrderedDictLRUCache : the same contract using collections.OrderedDict

Answering the conceptual follow-ups
-----------------------------------
Why not just a dict?
    A dict gives O(1) lookup, but eviction needs the *order of use*. To evict you
    must know which key is least-recently-used and re-rank a key on every access.
    A plain dict has no O(1) "move this existing key to the most-recent end".

Why a linked list?
    A doubly linked list splices a node out and back in at either end in O(1)
    *given a pointer to the node* — which the dict hands us directly. That is what
    makes "touch on access" O(1). An array/list would be O(n) to move an element.

What is O(1) here?
    Both get and put: the dict lookup is O(1), and every reorder/evict is a fixed
    number of pointer updates on the list. No scans, no shifts.

Can you use OrderedDict?
    Yes — see OrderedDictLRUCache. It is an ordered hash map with move_to_end and
    popitem(last=False), i.e. a dict + linked list already fused. Production code
    should use it (or functools.lru_cache); the manual version is the interview.

Can you implement it manually?
    Yes — LRUCache below, with sentinel head/tail nodes so there are no None
    edge cases at the ends.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any, Hashable, Iterator

Key = Hashable
Value = Any
_MISS = object()  # sentinel so a stored None is distinguishable from a miss


class _Node:
    """A doubly linked list node holding one cache entry."""

    __slots__ = ("key", "value", "prev", "next")

    def __init__(self, key: Key = None, value: Value = None) -> None:
        self.key = key
        self.value = value
        self.prev: _Node | None = None
        self.next: _Node | None = None


class LRUCache:
    """Manual dict + doubly linked list. The list runs:

        head <-> (most recent) <-> ... <-> (least recent) <-> tail

    head and tail are sentinels, so insert/remove never touch None at the ends.
    """

    def __init__(self, capacity: int) -> None:
        if capacity <= 0:
            raise ValueError("capacity must be positive")
        self._capacity = capacity
        self._map: dict[Key, _Node] = {}
        # Sentinels bracket the real nodes; MRU sits just after head.
        self._head = _Node()
        self._tail = _Node()
        self._head.next = self._tail
        self._tail.prev = self._head

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    def get(self, key: Key, default: Value = None) -> Value:
        node = self._map.get(key)
        if node is None:
            return default
        self._move_to_front(node)  # touched -> most recently used
        return node.value

    def put(self, key: Key, value: Value) -> None:
        node = self._map.get(key)
        if node is not None:
            node.value = value
            self._move_to_front(node)
            return

        node = _Node(key, value)
        self._map[key] = node
        self._add_front(node)
        if len(self._map) > self._capacity:
            self._evict_lru()

    # Read-only conveniences -------------------------------------------- #
    def __len__(self) -> int:
        return len(self._map)

    def __contains__(self, key: Key) -> bool:
        return key in self._map

    def peek(self, key: Key) -> Value:
        """Look up without affecting recency (useful for tests/inspection)."""
        node = self._map.get(key, None)
        return _MISS if node is None else node.value

    def keys_mru_to_lru(self) -> Iterator[Key]:
        node = self._head.next
        while node is not self._tail:
            yield node.key
            node = node.next

    # ------------------------------------------------------------------ #
    # Doubly-linked-list primitives (each O(1))
    # ------------------------------------------------------------------ #
    def _add_front(self, node: _Node) -> None:
        """Splice `node` in just after head (the most-recent position)."""
        first = self._head.next
        node.prev = self._head
        node.next = first
        self._head.next = node
        first.prev = node

    @staticmethod
    def _unlink(node: _Node) -> None:
        node.prev.next = node.next
        node.next.prev = node.prev

    def _move_to_front(self, node: _Node) -> None:
        self._unlink(node)
        self._add_front(node)

    def _evict_lru(self) -> None:
        """The node just before tail is least-recently-used."""
        lru = self._tail.prev
        self._unlink(lru)
        del self._map[lru.key]


class OrderedDictLRUCache:
    """The same contract backed by OrderedDict — the 'can you use OrderedDict?'
    answer. OrderedDict is itself a hash map fused with a linked list, so the
    recency bookkeeping reduces to move_to_end / popitem."""

    def __init__(self, capacity: int) -> None:
        if capacity <= 0:
            raise ValueError("capacity must be positive")
        self._capacity = capacity
        self._data: "OrderedDict[Key, Value]" = OrderedDict()

    def get(self, key: Key, default: Value = None) -> Value:
        if key not in self._data:
            return default
        self._data.move_to_end(key)        # mark most-recently-used
        return self._data[key]

    def put(self, key: Key, value: Value) -> None:
        if key in self._data:
            self._data.move_to_end(key)
        self._data[key] = value
        if len(self._data) > self._capacity:
            self._data.popitem(last=False)  # pop least-recently-used

    def __len__(self) -> int:
        return len(self._data)

    def __contains__(self, key: Key) -> bool:
        return key in self._data


if __name__ == "__main__":
    for name, cls in (("manual", LRUCache), ("ordereddict", OrderedDictLRUCache)):
        print(f"--- {name} ---")
        cache = cls(capacity=2)
        cache.put(1, "one")
        cache.put(2, "two")
        print("get 1 ->", cache.get(1))      # one (now 1 is MRU, 2 is LRU)
        cache.put(3, "three")                 # capacity exceeded -> evict 2
        print("get 2 ->", cache.get(2))       # None (evicted)
        cache.put(4, "four")                  # evict 1 (LRU)
        print("get 1 ->", cache.get(1))       # None (evicted)
        print("get 3 ->", cache.get(3))       # three
        print("get 4 ->", cache.get(4))       # four
        print()

    # Recency order is observable on the manual implementation.
    cache = LRUCache(capacity=3)
    for k, v in [(1, "a"), (2, "b"), (3, "c")]:
        cache.put(k, v)
    cache.get(1)                              # touch 1 -> becomes MRU
    cache.put(4, "d")                         # evicts 2 (the LRU after touching 1)
    print("order MRU->LRU:", list(cache.keys_mru_to_lru()))  # [4, 1, 3]
    print("2 evicted?", 2 not in cache)
