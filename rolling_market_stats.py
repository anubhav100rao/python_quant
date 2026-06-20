"""
Rolling Statistics over a Market Data stream.

Trades arrive as: timestamp, symbol, price, quantity.

Per symbol, over a rolling window, maintain in O(1) amortised per trade:
    - the last N trades (count window) / trades in the last T seconds (time window)
    - simple moving average of price
    - traded volume (sum of quantity)
    - max and min price in the window
    - VWAP (volume-weighted average price)

Data structures:
    - dict   -> symbol -> RollingWindow (per-symbol rolling state)
    - deque  -> the window of trades, evicted from the front
    - deque  -> two *monotonic* deques giving O(1) sliding max and min
    - running sums (price, quantity, price*quantity) for O(1) average and VWAP

The window policy is pluggable, which is what makes one class answer both
follow-ups:
    - count-based window : keep the most recent N trades
    - time-based window  : keep trades with timestamp > now - T

Why monotonic deques? Recomputing max/min over the window each time is O(window).
A deque kept decreasing (for max) / increasing (for min) yields the extreme at
its front in O(1), with each trade pushed and popped at most once -> O(1) amortised.

Prices/quantities use float (the natural type for averages and VWAP). Swap in
Decimal if exact money arithmetic is required; the running-sum approach still holds.
"""

from __future__ import annotations

import itertools
from collections import deque
from dataclasses import dataclass
from enum import Enum
from typing import Iterator


@dataclass(frozen=True, slots=True)
class Trade:
    timestamp: float
    symbol: str
    price: float
    quantity: float


class WindowPolicy(Enum):
    COUNT = "count"   # size = number of trades N
    TIME = "time"     # size = window length T in seconds


class RollingWindow:
    """Rolling statistics for a single instrument."""

    def __init__(self, policy: WindowPolicy, size: float) -> None:
        if size <= 0:
            raise ValueError("window size must be positive")
        self._policy = policy
        self._size = size
        self._trades: deque[tuple[int, Trade]] = deque()       # (seq, trade)
        self._max: deque[tuple[float, int]] = deque()          # decreasing prices
        self._min: deque[tuple[float, int]] = deque()          # increasing prices
        self._seq = itertools.count()
        # Running aggregates kept in sync with the window contents.
        self._sum_price = 0.0
        self._sum_qty = 0.0
        self._sum_price_qty = 0.0

    # ------------------------------------------------------------------ #
    # Mutation
    # ------------------------------------------------------------------ #
    def add(self, trade: Trade) -> None:
        seq = next(self._seq)
        self._trades.append((seq, trade))
        self._sum_price += trade.price
        self._sum_qty += trade.quantity
        self._sum_price_qty += trade.price * trade.quantity

        # Maintain monotonic deques (ties: keep the newer trade for clean eviction).
        while self._max and self._max[-1][0] <= trade.price:
            self._max.pop()
        self._max.append((trade.price, seq))
        while self._min and self._min[-1][0] >= trade.price:
            self._min.pop()
        self._min.append((trade.price, seq))

        self.expire(trade.timestamp)

    def expire(self, now: float) -> None:
        """Evict trades that have fallen out of the window. For a time window this
        can be called without a new trade to query 'as of now'."""
        if self._policy is WindowPolicy.COUNT:
            while len(self._trades) > self._size:
                self._pop_front()
        else:  # TIME
            cutoff = now - self._size
            while self._trades and self._trades[0][1].timestamp <= cutoff:
                self._pop_front()

    def _pop_front(self) -> None:
        seq, trade = self._trades.popleft()
        self._sum_price -= trade.price
        self._sum_qty -= trade.quantity
        self._sum_price_qty -= trade.price * trade.quantity
        # Drop the extreme from a monotonic deque only if it *is* the evicted trade.
        if self._max and self._max[0][1] == seq:
            self._max.popleft()
        if self._min and self._min[0][1] == seq:
            self._min.popleft()

    # ------------------------------------------------------------------ #
    # Queries (all O(1))
    # ------------------------------------------------------------------ #
    @property
    def count(self) -> int:
        return len(self._trades)

    @property
    def volume(self) -> float:
        return self._sum_qty

    def moving_average(self) -> float | None:
        return self._sum_price / len(self._trades) if self._trades else None

    def vwap(self) -> float | None:
        return self._sum_price_qty / self._sum_qty if self._sum_qty else None

    def max_price(self) -> float | None:
        return self._max[0][0] if self._max else None

    def min_price(self) -> float | None:
        return self._min[0][0] if self._min else None

    def trades(self) -> Iterator[Trade]:
        return (trade for _, trade in self._trades)


class MarketStats:
    """Per-symbol rolling statistics over a trade stream."""

    def __init__(self, policy: WindowPolicy, size: float) -> None:
        self._policy = policy
        self._size = size
        self._windows: dict[str, RollingWindow] = {}

    @classmethod
    def count_based(cls, n: int) -> "MarketStats":
        return cls(WindowPolicy.COUNT, n)

    @classmethod
    def time_based(cls, seconds: float) -> "MarketStats":
        return cls(WindowPolicy.TIME, seconds)

    def record(self, trade: Trade) -> None:
        window = self._windows.get(trade.symbol)
        if window is None:
            window = self._windows[trade.symbol] = RollingWindow(self._policy, self._size)
        window.add(trade)

    def window(self, symbol: str) -> RollingWindow | None:
        return self._windows.get(symbol)


def _fmt(value: float | None) -> str:
    return "-" if value is None else f"{value:.3f}"


if __name__ == "__main__":
    trades = [
        Trade(1.0, "AAPL", 100.0, 10),
        Trade(2.0, "MSFT", 300.0, 5),
        Trade(3.0, "AAPL", 102.0, 5),
        Trade(4.0, "AAPL", 101.0, 20),
        Trade(9.0, "AAPL", 103.0, 8),
        Trade(15.0, "AAPL", 99.0, 12),
    ]

    print("=== count-based window: last 3 AAPL trades ===")
    count_stats = MarketStats.count_based(3)
    for t in trades:
        count_stats.record(t)
    aapl = count_stats.window("AAPL")
    print("  last 3 prices:", [t.price for t in aapl.trades()])
    print("  moving avg :", _fmt(aapl.moving_average()))
    print("  vwap       :", _fmt(aapl.vwap()))
    print("  max / min  :", _fmt(aapl.max_price()), "/", _fmt(aapl.min_price()))
    print("  volume     :", _fmt(aapl.volume))

    print("\n=== time-based window: AAPL trades in the last 10s ===")
    time_stats = MarketStats.time_based(10)
    for t in trades:
        time_stats.record(t)
    aapl_t = time_stats.window("AAPL")
    # Last trade is t=15, window is (5, 15] -> keeps t=9, t=15 (t=1,3,4 expired).
    print("  in-window prices:", [t.price for t in aapl_t.trades()])
    print("  moving avg :", _fmt(aapl_t.moving_average()))
    print("  vwap       :", _fmt(aapl_t.vwap()))
    print("  max / min  :", _fmt(aapl_t.max_price()), "/", _fmt(aapl_t.min_price()))
    print("  volume(10s):", _fmt(aapl_t.volume))

    print("\n=== per-symbol isolation ===")
    print("  MSFT volume:", _fmt(time_stats.window("MSFT").volume))
