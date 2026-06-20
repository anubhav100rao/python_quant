"""
Median from a Data Stream.

    ADD number
    GET_MEDIAN

Core idea: split the values into two halves kept balanced in size.
    - `low`  : a max-heap holding the smaller half (stored negated, since heapq
               is a min-heap) -> its top is the largest of the small half.
    - `high` : a min-heap holding the larger half -> its top is the smallest of
               the large half.
With sizes kept equal (even count) or low one larger (odd count), the median is
either low's top, or the average of the two tops. ADD is O(log n), GET is O(1).

Follow-ups:
    - remove number     : RemovableMedianFinder.remove (lazy deletion)
    - duplicate values  : handled — the delete map counts pending removals, so
                          removing one duplicate leaves the others intact.
    - lazy deletion     : removed values stay physically in the heaps and are
                          discarded only when they surface at a heap top.
    - sliding window    : sliding_window_median = add new + remove oldest as the
                          window slides, on top of the removable finder.
"""

from __future__ import annotations

import heapq
from collections import defaultdict

from sortedcontainers import SortedList


class MedianFinder:
    """Base two-heap median for an append-only stream (no removals)."""

    def __init__(self) -> None:
        self._low: list[int] = []   # max-heap (negated) : smaller half
        self._high: list[int] = []  # min-heap          : larger half

    def add(self, num: float) -> None:
        # Tentatively place into low, then shift its max over to high.
        heapq.heappush(self._low, -num)
        heapq.heappush(self._high, -heapq.heappop(self._low))
        # Keep low the same size as high, or exactly one larger.
        if len(self._high) > len(self._low):
            heapq.heappush(self._low, -heapq.heappop(self._high))

    def get_median(self) -> float | None:
        if not self._low:
            return None
        if len(self._low) > len(self._high):
            return float(-self._low[0])
        return (-self._low[0] + self._high[0]) / 2.0


class RemovableMedianFinder:
    """Two-heap median that also supports remove(num) via lazy deletion.

    `_pending` counts values logically removed but still physically present in a
    heap. A value is only popped for real once it reaches a heap top (`_prune`).
    `_low_size` / `_high_size` track the *effective* (non-deleted) sizes that the
    balance invariant is maintained against.
    """

    def __init__(self) -> None:
        self._low: list[float] = []   # max-heap (negated)
        self._high: list[float] = []  # min-heap
        self._pending: dict[float, int] = defaultdict(int)
        self._low_size = 0
        self._high_size = 0

    # -- lazy-deletion helpers ------------------------------------------ #
    def _prune_low(self) -> None:
        while self._low and self._pending[-self._low[0]] > 0:
            self._pending[-self._low[0]] -= 1
            heapq.heappop(self._low)

    def _prune_high(self) -> None:
        while self._high and self._pending[self._high[0]] > 0:
            self._pending[self._high[0]] -= 1
            heapq.heappop(self._high)

    def _rebalance(self) -> None:
        """Restore: low_size == high_size, or low_size == high_size + 1."""
        if self._low_size > self._high_size + 1:
            self._prune_low()
            heapq.heappush(self._high, -heapq.heappop(self._low))
            self._low_size -= 1
            self._high_size += 1
        elif self._low_size < self._high_size:
            self._prune_high()
            heapq.heappush(self._low, -heapq.heappop(self._high))
            self._high_size -= 1
            self._low_size += 1

    # -- public API ------------------------------------------------------ #
    def add(self, num: float) -> None:
        # Clear any stale tops left by earlier removals, so comparisons below
        # see live values.
        self._prune_low()
        self._prune_high()
        if not self._low or num <= -self._low[0]:
            heapq.heappush(self._low, -num)
            self._low_size += 1
        else:
            heapq.heappush(self._high, num)
            self._high_size += 1
        self._rebalance()

    def remove(self, num: float) -> None:
        # Prune stale tops *before* marking `num`, otherwise pruning could pop the
        # very element we are about to classify and throw the size counts off.
        self._prune_low()
        self._prune_high()
        self._pending[num] += 1
        # Decrement the side `num` belongs to; prune only if it is that side's top.
        if self._low and num <= -self._low[0]:
            self._low_size -= 1
            if num == -self._low[0]:
                self._prune_low()
        else:
            self._high_size -= 1
            if num == self._high[0]:
                self._prune_high()
        self._rebalance()

    def get_median(self) -> float | None:
        self._prune_low()
        self._prune_high()
        if self._low_size + self._high_size == 0:
            return None
        if self._low_size > self._high_size:
            return float(-self._low[0])
        return (-self._low[0] + self._high[0]) / 2.0


def sliding_window_median(nums: list[float], k: int) -> list[float]:
    """Median of every length-k window, via add-new / remove-oldest."""
    if k <= 0:
        raise ValueError("k must be positive")
    finder = RemovableMedianFinder()
    medians: list[float] = []
    for i, value in enumerate(nums):
        finder.add(value)
        if i >= k:
            finder.remove(nums[i - k])  # slide off the element leaving the window
        if i >= k - 1:
            medians.append(finder.get_median())
    return medians


def sliding_window_median_sortedlist(nums: list[float], k: int) -> list[float]:
    """Same result via a SortedList — O(log k) add/remove, and obviously correct
    (no lazy-deletion bookkeeping). A great answer when sortedcontainers is
    available; the two-heap version is the one to know when it is not."""
    if k <= 0:
        raise ValueError("k must be positive")
    window = SortedList(nums[:k])
    mid = k // 2

    def median() -> float:
        if k % 2:
            return float(window[mid])
        return (window[mid - 1] + window[mid]) / 2.0

    medians = [median()]
    for i in range(k, len(nums)):
        window.add(nums[i])
        window.remove(nums[i - k])
        medians.append(median())
    return medians


if __name__ == "__main__":
    print("=== streaming median ===")
    mf = MedianFinder()
    for n in [5, 15, 1, 3]:
        mf.add(n)
        print(f"  add {n:>2} -> median {mf.get_median()}")
    #   5 -> 5 ; 15 -> 10 ; 1 -> 5 ; 3 -> 4

    print("\n=== removable median (with duplicates) ===")
    rf = RemovableMedianFinder()
    for n in [1, 2, 2, 2, 3]:
        rf.add(n)
    print("  median of [1,2,2,2,3]:", rf.get_median())   # 2
    rf.remove(2)                                          # one duplicate gone
    print("  after remove one 2 -> [1,2,2,3]:", rf.get_median())  # 2.0
    rf.remove(1)
    print("  after remove 1     -> [2,2,3]:", rf.get_median())    # 2

    print("\n=== sliding window median (LeetCode 480) ===")
    nums = [1, 3, -1, -3, 5, 3, 6, 7]
    print("  nums:", nums, "k=3")
    print("  two-heap  ->", sliding_window_median(nums, 3))
    print("  sortedlist->", sliding_window_median_sortedlist(nums, 3))
    #   expected [1.0, -1.0, -1.0, 3.0, 5.0, 6.0] from both
