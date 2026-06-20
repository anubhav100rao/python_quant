"""
Top K Most Active Symbols by total traded volume.

Events arrive as: symbol, volume  (volume may be negative — corrections / decreases).

    update(symbol, volume)   accumulate volume
    top_k(k)                 the k symbols with the highest total volume

Two implementations, matching the follow-ups:

    TopKActiveSymbols   exact, with a dict of counts + a lazy max-heap.
                        O(log n) update, O(k log n) query amortised. Handles
                        decreasing counts: a heap entry whose snapshot no longer
                        matches the live count is discarded on query (lazy
                        deletion), and the heap is rebuilt when it fills with
                        stale entries.

    ApproximateTopK     bounded memory via the Space-Saving algorithm: track at
                        most `capacity` counters regardless of how many distinct
                        symbols appear. For massive symbol cardinality where you
                        cannot store every symbol. Approximate, additive streams.

    TopKActiveSymbolsIndexed
                        exact, with a second index: dict (symbol -> volume) plus
                        a SortedDict (volume -> set of symbols). Updates move a
                        symbol between volume buckets in O(log n); top_k walks the
                        SortedDict from the highest volume down in O(k + log n).
                        Decreasing counts need no special handling — there are no
                        stale entries to reconcile, unlike the lazy heap.

Which to use:
    - updates frequent, queries rare : a plain dict + heapq.nlargest on demand
      is simplest (see `top_k_by_scan`); no heap maintenance between queries.
    - updates AND queries frequent   : TopKActiveSymbols keeps a heap warm so a
      query does not rescan all symbols.
    - cannot fit all symbols          : ApproximateTopK.
"""

from __future__ import annotations

import heapq
from typing import Hashable

from sortedcontainers import SortedDict

Symbol = Hashable


# --------------------------------------------------------------------------- #
# Exact: dict counts + lazy max-heap
# --------------------------------------------------------------------------- #
class TopKActiveSymbols:
    def __init__(self, compact_factor: float = 2.0, min_heap: int = 32) -> None:
        self._counts: dict[Symbol, float] = {}
        # Max-heap of (-count_snapshot, symbol); snapshots may be stale.
        self._heap: list[tuple[float, Symbol]] = []
        self._compact_factor = compact_factor
        self._min_heap = min_heap

    def update(self, symbol: Symbol, volume: float) -> None:
        self._counts[symbol] = self._counts.get(symbol, 0) + volume
        heapq.heappush(self._heap, (-self._counts[symbol], symbol))
        self._maybe_compact()

    def total(self, symbol: Symbol) -> float:
        return self._counts.get(symbol, 0)

    def top_k(self, k: int) -> list[tuple[Symbol, float]]:
        """Exact top-k. Pops stale/duplicate heap entries (lazy deletion) and
        re-pushes the valid ones it surfaced so the heap stays warm."""
        if k <= 0:
            return []
        result: list[tuple[Symbol, float]] = []
        seen: set[Symbol] = set()
        keep: list[tuple[float, Symbol]] = []
        while self._heap and len(result) < k:
            neg, symbol = heapq.heappop(self._heap)
            count = -neg
            if symbol in seen or self._counts.get(symbol) != count:
                continue  # duplicate already emitted, or a stale snapshot
            result.append((symbol, count))
            seen.add(symbol)
            keep.append((neg, symbol))
        for entry in keep:  # the surfaced top-k are still valid -> put them back
            heapq.heappush(self._heap, entry)
        return result

    def top_k_by_scan(self, k: int) -> list[tuple[Symbol, float]]:
        """Exact top-k by scanning the dict — O(n log k), no heap state needed.
        Best when queries are rare relative to updates."""
        if k <= 0:
            return []
        return heapq.nlargest(k, self._counts.items(), key=lambda kv: kv[1])

    def _maybe_compact(self) -> None:
        """Rebuild the heap once stale entries dominate, bounding memory."""
        if (
            len(self._heap) > self._min_heap
            and len(self._heap) > self._compact_factor * max(1, len(self._counts))
        ):
            self._heap = [(-count, sym) for sym, count in self._counts.items()]
            heapq.heapify(self._heap)


# --------------------------------------------------------------------------- #
# Approximate: Space-Saving (bounded memory heavy hitters)
# --------------------------------------------------------------------------- #
class ApproximateTopK:
    """Track at most `capacity` symbols. A never-before-seen symbol on a full
    summary evicts the current minimum and inherits its count as an error bound.
    Guarantees: any true heavy hitter (volume above total/capacity) is retained;
    reported counts are upper bounds with `error` as the overestimate."""

    def __init__(self, capacity: int) -> None:
        if capacity <= 0:
            raise ValueError("capacity must be positive")
        self._capacity = capacity
        self._counts: dict[Symbol, float] = {}
        self._error: dict[Symbol, float] = {}

    def update(self, symbol: Symbol, volume: float) -> None:
        if symbol in self._counts:
            self._counts[symbol] += volume
        elif len(self._counts) < self._capacity:
            self._counts[symbol] = volume
            self._error[symbol] = 0
        else:
            victim = min(self._counts, key=self._counts.__getitem__)
            min_count = self._counts.pop(victim)
            del self._error[victim]
            self._counts[symbol] = min_count + volume
            self._error[symbol] = min_count  # we may have over-counted by this much

    def top_k(self, k: int) -> list[tuple[Symbol, float, float]]:
        """Returns (symbol, estimated_volume, max_error), highest first."""
        if k <= 0:
            return []
        ranked = sorted(self._counts.items(), key=lambda kv: kv[1], reverse=True)
        return [(sym, count, self._error[sym]) for sym, count in ranked[:k]]


# --------------------------------------------------------------------------- #
# Exact: dict counts + inverted index (SortedDict: volume -> symbols)
# --------------------------------------------------------------------------- #
class TopKActiveSymbolsIndexed:
    """Keep two synchronised maps:

        _volume    : symbol -> total volume
        _by_volume : volume -> set of symbols with that volume (sorted by volume)

    A write updates both: the symbol is pulled out of its old volume bucket and
    dropped into the new one. A read walks `_by_volume` from the largest volume
    downward, so no heap, no stale entries, and decreasing counts are free.
    """

    def __init__(self) -> None:
        self._volume: dict[Symbol, float] = {}
        self._by_volume: SortedDict = SortedDict()  # volume -> set[symbol]

    def update(self, symbol: Symbol, volume: float) -> None:
        old = self._volume.get(symbol)
        if old is not None:
            bucket = self._by_volume[old]
            bucket.discard(symbol)
            if not bucket:                      # keep the index free of empty buckets
                del self._by_volume[old]

        new = (old or 0) + volume
        self._volume[symbol] = new
        self._by_volume.setdefault(new, set()).add(symbol)

    def total(self, symbol: Symbol) -> float:
        return self._volume.get(symbol, 0)

    def top_k(self, k: int) -> list[tuple[Symbol, float]]:
        """Exact top-k by walking volumes high -> low. Ties broken by sorting the
        bucket so the output is deterministic."""
        if k <= 0:
            return []
        result: list[tuple[Symbol, float]] = []
        for vol in reversed(self._by_volume):   # SortedDict yields keys descending
            for symbol in sorted(self._by_volume[vol]):
                result.append((symbol, vol))
                if len(result) == k:
                    return result
        return result


if __name__ == "__main__":
    events = [
        ("AAPL", 100), ("MSFT", 50), ("GOOG", 80),
        ("AAPL", 30), ("MSFT", -20),          # MSFT volume decreases
        ("TSLA", 200), ("GOOG", 40),
    ]

    print("=== exact (lazy heap) ===")
    exact = TopKActiveSymbols()
    for sym, vol in events:
        exact.update(sym, vol)
    # totals: AAPL 130, MSFT 30, GOOG 120, TSLA 200
    print("  top 3 (heap):", exact.top_k(3))
    print("  top 3 (scan):", exact.top_k_by_scan(3))   # cross-check, must match
    print("  MSFT total after decrease:", exact.total("MSFT"))

    print("\n=== exact handles continued updates ===")
    exact.update("MSFT", 500)                            # MSFT jumps to the top
    print("  top 3 (heap):", exact.top_k(3))

    print("\n=== exact (SortedDict inverted index) ===")
    indexed = TopKActiveSymbolsIndexed()
    for sym, vol in events:
        indexed.update(sym, vol)
    print("  top 3 (index):", indexed.top_k(3))         # must match the heap/scan
    print("  MSFT total after decrease:", indexed.total("MSFT"))
    indexed.update("MSFT", 500)
    print("  top 3 after MSFT jump:", indexed.top_k(3))

    print("\n=== approximate (Space-Saving, capacity 3) ===")
    approx = ApproximateTopK(capacity=3)
    for sym, vol in [("A", 5), ("B", 4), ("C", 3), ("D", 2), ("A", 5), ("D", 6)]:
        approx.update(sym, vol)
    print("  top 3 (symbol, est, max_error):", approx.top_k(3))
