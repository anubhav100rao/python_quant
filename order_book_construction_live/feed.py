"""
TASK 9 -- Snapshot + incremental updates with sequence numbers.
===============================================================

The escalation: instead of a clean event list, you now consume a market-data
feed. Each message carries a monotonically increasing `seq`. You may also get a
periodic SNAPSHOT that restates the whole book as of some sequence.

Real-world rules you should implement and be ready to justify:

  - Process incrementals strictly in `seq` order, one at a time.
  - DUPLICATE / OLD message (seq <= last applied) -> drop it.
  - GAP (seq > last applied + 1) -> you've missed messages. You cannot trust the
    book anymore. The standard recovery is: buffer incoming incrementals and
    request/await a fresh SNAPSHOT, then replay buffered messages whose seq is
    after the snapshot.
  - SNAPSHOT(seq=N) -> rebuild the book from scratch as of N; afterwards only
    apply incrementals with seq > N.

This module is a thin sequencing layer on top of OrderBook. Implement FeedHandler.
Run:  pytest tests/ -k task9
"""

from __future__ import annotations

from order_book import OrderBook, apply_event


class FeedHandler:
    def __init__(self) -> None:
        self.book = OrderBook()
        self.last_seq: int | None = None     # last successfully applied seq
        self.in_recovery = False
        self._buffer: list[dict] = []         # incrementals held during a gap

    def on_snapshot(self, seq: int, orders: list[dict]) -> None:
        """Rebuild the book as of `seq` from a list of resting orders, then exit
        recovery and replay any buffered incrementals with seq > snapshot seq.

        TODO(task9):
          - reset self.book to a fresh OrderBook and load `orders` (each dict is
            an ADD-shaped record: order_id, side, price, qty)
          - set last_seq = seq, clear in_recovery
          - replay buffered messages in seq order, dropping seq <= snapshot seq,
            applying the rest via self.on_incremental (mind re-buffering edge cases)
        """
        raise NotImplementedError("task9: implement on_snapshot")

    def on_incremental(self, msg: dict) -> None:
        """Apply one incremental message. `msg` has a `seq` plus the usual
        ADD/CANCEL/MODIFY event fields.

        TODO(task9):
          - first message ever (last_seq is None): you can't validate continuity
            without a snapshot -> enter recovery and buffer it (state your policy)
          - seq <= last_seq            -> duplicate/old, drop
          - seq == last_seq + 1        -> apply via apply_event(self.book, msg),
                                          advance last_seq
          - seq  > last_seq + 1        -> GAP: enter recovery, buffer the message
          - while in_recovery          -> buffer everything until a snapshot heals it
        """
        raise NotImplementedError("task9: implement on_incremental")
