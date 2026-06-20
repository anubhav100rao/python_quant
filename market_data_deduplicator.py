"""
Market Data Stream Deduplicator.

Consumes market data updates of the form:

    symbol, sequence_number, price, quantity

and produces a clean, in-order, de-duplicated stream of *valid* updates, while
reporting every anomaly it sees.

Design (matches the suggested data structures):
    - dict  -> per-channel "expected next sequence" watermark (the dedup anchor)
    - set   -> sequence numbers already seen on a channel (exact-replay dedup)
    - heap  -> per-channel min-heap buffering out-of-order (future) updates

Sequencing is configurable:
    - SequenceMode.PER_SYMBOL : each symbol has its own sequence space (default,
                                and the common case for exchange feeds)
    - SequenceMode.GLOBAL     : one sequence space shared across all symbols

Follow-ups handled:
    - per-symbol / global sequence numbers : SequenceMode
    - out-of-order messages                : buffered in a per-channel heap until
                                             the gap before them fills
    - missing sequence numbers             : a gap that never fills within the
                                             time window (or by end of stream)
    - late messages                        : an update older than the watermark
                                             that was never a known gap -> dropped
    - replay mode                          : processing is idempotent — re-feeding
                                             delivered messages yields DUPLICATE,
                                             and re-feeding a missing one yields
                                             RECOVERED, so a recovery snapshot can
                                             be replayed safely (see `replay`)
"""

from __future__ import annotations

import heapq
import itertools
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum


class SequenceMode(Enum):
    PER_SYMBOL = "per_symbol"
    GLOBAL = "global"


_GLOBAL_KEY = "__global__"


@dataclass(frozen=True, slots=True)
class MarketDataUpdate:
    symbol: str
    sequence_number: int
    price: Decimal
    quantity: int
    # Arrival timestamp (seconds). Drives the out-of-order grace window; pass a
    # monotonically increasing counter if the feed has no usable clock.
    timestamp: float = 0.0

    @classmethod
    def parse(cls, line: str, timestamp: float = 0.0) -> "MarketDataUpdate":
        """Parse a 'symbol, sequence_number, price, quantity' line."""
        symbol, seq, price, qty = (part.strip() for part in line.split(","))
        return cls(symbol, int(seq), Decimal(price), int(qty), timestamp)


class EventType(Enum):
    ACCEPTED = "ACCEPTED"
    DUPLICATE = "DUPLICATE"
    OUT_OF_ORDER = "OUT_OF_ORDER"
    MISSING = "MISSING"
    LATE = "LATE"
    RECOVERED = "RECOVERED"
    INVALID = "INVALID"


@dataclass(frozen=True, slots=True)
class Event:
    type: EventType
    symbol: str
    sequence_number: int
    detail: str

    def __str__(self) -> str:
        return f"[{self.type.value}] {self.symbol} seq={self.sequence_number}: {self.detail}"


@dataclass(slots=True)
class _Channel:
    """Per-sequence-space state. One per symbol (PER_SYMBOL) or one total (GLOBAL)."""

    expected: int | None = None              # next seq we want; None until first seen
    seen: set[int] = field(default_factory=set)
    missing: set[int] = field(default_factory=set)
    # Min-heap of (seq, arrival_ts, update) for updates ahead of `expected`.
    buffer: list[tuple[int, float, MarketDataUpdate]] = field(default_factory=list)


class MarketDataDeduplicator:
    """Stream deduplicator. Feed updates with :meth:`process`; call :meth:`close`
    at end of stream to flush buffered updates and finalise missing gaps."""

    def __init__(
        self, mode: SequenceMode = SequenceMode.PER_SYMBOL, window: float = 5.0
    ) -> None:
        self._mode = mode
        self._window = window
        self._channels: dict[str, _Channel] = {}
        self._latest: dict[str, MarketDataUpdate] = {}  # newest accepted per symbol
        self._accepted: list[MarketDataUpdate] = []     # clean ordered output
        self._events: list[Event] = []

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    def process(self, update: MarketDataUpdate) -> list[MarketDataUpdate]:
        """Ingest one update. Returns the updates *delivered* as a result of this
        call (usually 0 or 1, but more if a buffered run drains)."""
        start = len(self._accepted)

        if not self._is_valid(update):
            self._record(EventType.INVALID, update, "non-positive price or negative quantity")
            return []

        channel = self._channel_for(update.symbol)
        self._recover_timed_out_gaps(channel, update.symbol, update.timestamp)

        seq = update.sequence_number
        if channel.expected is None:
            channel.expected = seq  # first message on the channel sets the baseline

        if seq in channel.seen:
            self._record(EventType.DUPLICATE, update, "already processed")
        elif seq in channel.missing:
            channel.missing.discard(seq)
            channel.seen.add(seq)
            self._deliver(update)
            self._record(EventType.RECOVERED, update, "filled a previously missing gap")
        elif seq < channel.expected:
            self._record(EventType.LATE, update, f"older than expected {channel.expected}")
        elif seq == channel.expected:
            channel.seen.add(seq)
            self._deliver(update)
            channel.expected += 1
            self._drain(channel)
        else:  # seq > expected: future update, buffer until the gap fills
            channel.seen.add(seq)
            heapq.heappush(channel.buffer, (seq, update.timestamp, update))
            self._record(EventType.OUT_OF_ORDER, update, f"ahead of expected {channel.expected}")

        return self._accepted[start:]

    def replay(self, updates: list[MarketDataUpdate]) -> list[MarketDataUpdate]:
        """Replay a (possibly overlapping) batch — e.g. a recovery snapshot.
        Safe because processing is idempotent: already-delivered sequences are
        reported DUPLICATE and missing ones are filled as RECOVERED."""
        delivered: list[MarketDataUpdate] = []
        for update in updates:
            delivered.extend(self.process(update))
        return delivered

    def close(self) -> None:
        """End of stream: flush every channel, declaring any leftover gap MISSING
        regardless of the time window."""
        for symbol, channel in self._channels.items():
            while channel.buffer:
                head_seq = channel.buffer[0][0]
                self._declare_missing(channel, symbol, channel.expected, head_seq)
                channel.expected = head_seq
                self._drain(channel)

    # Read-only views ---------------------------------------------------- #
    def accepted(self) -> list[MarketDataUpdate]:
        return list(self._accepted)

    def events(self) -> list[Event]:
        return list(self._events)

    def latest(self, symbol: str) -> MarketDataUpdate | None:
        return self._latest.get(symbol)

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #
    @staticmethod
    def _is_valid(update: MarketDataUpdate) -> bool:
        return update.price > 0 and update.quantity >= 0

    def _channel_for(self, symbol: str) -> _Channel:
        key = symbol if self._mode is SequenceMode.PER_SYMBOL else _GLOBAL_KEY
        channel = self._channels.get(key)
        if channel is None:
            channel = self._channels[key] = _Channel()
        return channel

    def _deliver(self, update: MarketDataUpdate) -> None:
        """Emit an accepted update and refresh the per-symbol latest snapshot
        (only if this update is newer than what we already hold)."""
        self._accepted.append(update)
        current = self._latest.get(update.symbol)
        if current is None or update.sequence_number > current.sequence_number:
            self._latest[update.symbol] = update
        self._events.append(
            Event(EventType.ACCEPTED, update.symbol, update.sequence_number, "delivered")
        )

    def _drain(self, channel: _Channel) -> None:
        """Deliver buffered updates that are now contiguous with `expected`."""
        while channel.buffer and channel.buffer[0][0] == channel.expected:
            _, _, update = heapq.heappop(channel.buffer)
            self._deliver(update)
            channel.expected += 1

    def _recover_timed_out_gaps(self, channel: _Channel, symbol: str, now: float) -> None:
        """Declare a gap MISSING once the update waiting behind it has exceeded
        the grace window, then advance past the gap."""
        while channel.buffer:
            head_seq, head_ts, _ = channel.buffer[0]
            if head_seq == channel.expected:
                self._drain(channel)
                continue
            if now - head_ts <= self._window:
                break  # still within the window; keep waiting for the gap to fill
            self._declare_missing(channel, symbol, channel.expected, head_seq)
            channel.expected = head_seq
            self._drain(channel)

    def _declare_missing(self, channel: _Channel, symbol: str, start: int | None, stop: int) -> None:
        if start is None:
            return
        for seq in range(start, stop):
            if seq not in channel.seen and seq not in channel.missing:
                channel.missing.add(seq)
                self._events.append(
                    Event(EventType.MISSING, symbol, seq, "gap never filled")
                )

    def _record(self, type_: EventType, update: MarketDataUpdate, detail: str) -> None:
        self._events.append(Event(type_, update.symbol, update.sequence_number, detail))


if __name__ == "__main__":
    U = MarketDataUpdate
    D = Decimal
    # (symbol, seq, price, quantity, arrival_ts)
    stream = [
        U("AAPL", 1, D("150.00"), 100, 0),
        U("AAPL", 2, D("150.50"), 200, 1),
        U("AAPL", 2, D("150.50"), 200, 1),    # duplicate / replay
        U("AAPL", 4, D("151.00"), 150, 2),    # out-of-order (expected 3) -> buffered
        U("AAPL", 3, D("150.70"), 100, 3),    # fills the gap; 3 then 4 drain
        U("MSFT", 1, D("300.00"), 50, 0),
        U("MSFT", 3, D("301.00"), 60, 10),    # out-of-order (expected 2) -> buffered
        U("MSFT", 4, D("302.00"), 70, 16),    # seq 2 waited > 5s -> MISSING; 3,4 drain
        U("GOOG", 5, D("2800.00"), 10, 0),    # first GOOG msg: baseline = seq 5
        U("GOOG", 3, D("2799.00"), 5, 1),     # below baseline, never a gap -> LATE
        U("AAPL", 5, D("-1.00"), 100, 18),    # invalid price -> rejected
    ]

    dedup = MarketDataDeduplicator(mode=SequenceMode.PER_SYMBOL, window=5.0)
    for upd in stream:
        dedup.process(upd)

    # Replay a recovery snapshot containing the lost MSFT seq 2 plus a re-send.
    dedup.replay([
        U("MSFT", 2, D("300.50"), 55, 20),    # recovers the missing gap
        U("MSFT", 3, D("301.00"), 60, 20),    # already delivered -> duplicate
    ])
    dedup.close()

    print("Events:")
    for event in dedup.events():
        print(f"  {event}")

    print("\nClean accepted stream:")
    for upd in dedup.accepted():
        print(f"  {upd.symbol} seq={upd.sequence_number} {upd.price} x{upd.quantity}")

    print("\nLatest price per symbol:")
    for sym in ("AAPL", "MSFT", "GOOG"):
        last = dedup.latest(sym)
        print(f"  {sym}: {last.price} x{last.quantity} (seq {last.sequence_number})" if last else f"  {sym}: -")
