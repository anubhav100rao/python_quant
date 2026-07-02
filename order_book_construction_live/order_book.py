"""
Order Book Reconstruction  --  LIVE PRACTICE  (IMC-style RLPS round)
====================================================================

You have been handed a PARTIAL limit order book. Some methods are implemented
(and one or two have BUGS), several are stubbed out with `NotImplementedError`.

The interviewer will escalate. Work top-to-bottom through TASKS.md. After each
task, run the matching test group to get instant feedback:

    pytest tests/ -k task0      # the bug-fix warm-up
    pytest tests/ -k task1      # cancel
    pytest tests/                # everything

------------------------------------------------------------------------------
DESIGN (the baseline you were handed)
------------------------------------------------------------------------------
We deliberately use `heapq` (NOT sortedcontainers) because the classic pitfall
of this problem -- and the most likely follow-up -- is lazy deletion from a
binary heap. Keep these invariants in your head:

    orders   : order_id -> Order                (the source of truth)
    bid_qty  : price    -> total resting qty    (aggregated depth, bid side)
    ask_qty  : price    -> total resting qty    (aggregated depth, ask side)
    _bids    : max-heap of prices, stored as -price   (may hold STALE prices)
    _asks    : min-heap of prices                      (may hold STALE prices)

A price in a heap is "stale" if its entry in {bid,ask}_qty is missing or 0.
Any method that reads the top of a heap MUST first pop off stale prices.
This is the heart of the problem -- get it right once in `_clean_top` and reuse.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass


BID, ASK = "B", "S"


@dataclass
class Order:
    order_id: str
    side: str          # "B" (buy/bid) or "S" (sell/ask)
    price: int
    qty: int


class OrderBookError(Exception):
    """Raised for protocol violations (unknown cancel/modify, bad qty, ...).

    Follow-up question you should be ready to answer out loud:
    'Do you raise or silently ignore an invalid cancel?'  -> see TASKS.md task 5.
    """
    


class OrderBook:
    def __init__(self) -> None:
        self.orders: dict[str, Order] = {}
        self.bid_qty: dict[int, int] = {}
        self.ask_qty: dict[int, int] = {}
        self._bids: list[int] = []   # max-heap: push -price
        self._asks: list[int] = []   # min-heap: push  price

    # ------------------------------------------------------------------ #
    # internal helpers
    # ------------------------------------------------------------------ #
    def _qty_map(self, side: str) -> dict[int, int]:
        return self.bid_qty if side == BID else self.ask_qty

    def _heap(self, side: str) -> list[int]:
        return self._bids if side == BID else self._asks

    def _add_to_level(self, side: str, price: int, qty: int) -> None:
        """Aggregate `qty` onto a price level and make sure the price is
        reachable from the heap. Pushing a duplicate price is fine -- the
        lazy-deletion logic tolerates stale/duplicate heap entries."""
        qmap = self._qty_map(side)
        if price not in qmap:
            qmap[price] = 0
            heapq.heappush(self._heap(side), -price if side == BID else price)
        qmap[price] += qty

    def _remove_from_level(self, side: str, price: int, qty: int) -> None:
        """Subtract `qty` from a price level; drop the level dict entry when it
        reaches 0. We do NOT touch the heap here -- the stale price is cleaned
        lazily the next time someone reads the top. (That is the whole point.)"""
        qmap = self._qty_map(side)
        qmap[price] -= qty
        if qmap[price] <= 0:
            del qmap[price]

    def _clean_top(self, side: str) -> int | None:
        """Pop stale prices off the top of `side`'s heap and return the live
        best price (or None if that side is empty).

        TODO(task0): THIS IS THE ONE METHOD EVERYTHING ELSE LEANS ON.
        Implement lazy deletion correctly:
          - peek the heap top (remember bids are stored negated)
          - if that price is missing from the qty map, it's stale -> pop & retry
          - return the first live price you find, else None
        Decide deliberately: do you also dedupe repeated live prices? (Not
        required for correctness, but be ready to discuss heap growth.)
        """
        raise NotImplementedError("task0: implement lazy-deletion _clean_top")

    # ------------------------------------------------------------------ #
    # GIVEN (working) -- study this; the stubs mirror its shape
    # ------------------------------------------------------------------ #
    def add(self, order_id: str, side: str, price: int, qty: int) -> None:
        """Add a new resting order. Given to you, fully working."""
        if qty <= 0 or price <= 0:
            raise OrderBookError(f"bad add: price={price} qty={qty}")
        if order_id in self.orders:
            raise OrderBookError(f"duplicate order_id: {order_id}")
        if side not in (BID, ASK):
            raise OrderBookError(f"bad side: {side!r}")

        self.orders[order_id] = Order(order_id, side, price, qty)
        self._add_to_level(side, price, qty)

    # ------------------------------------------------------------------ #
    # TASK 0 -- BUG FIX (warm-up). These read the book. They are wired up but
    # WRONG: they ignore stale heap entries, so after a cancel they can report
    # a price that no longer exists. Route them through _clean_top instead.
    # ------------------------------------------------------------------ #
    def best_bid(self) -> int | None:
        # BUG: returns the raw heap top, which may be stale after a cancel.
        # FIX(task0): return self._clean_top(BID)
        if not self._bids:
            return None
        return -self._bids[0]

    def best_ask(self) -> int | None:
        # BUG: same stale-top problem as best_bid.
        # FIX(task0): return self._clean_top(ASK)
        if not self._asks:
            return None
        return self._asks[0]

    # ------------------------------------------------------------------ #
    # TASK 1 -- CANCEL (partial + full)
    # ------------------------------------------------------------------ #
    def cancel(self, order_id: str, qty: int | None = None) -> None:
        """Cancel `qty` from an order; `qty=None` means cancel it in full.

        TODO(task1):
          - unknown order_id -> see task 5 (raise vs ignore); for now raise
            OrderBookError. Keep the policy in ONE place so it's easy to flip.
          - qty is None or qty >= resting qty  -> full cancel (remove the Order)
          - 0 < qty < resting qty               -> partial: shrink the Order and
            the aggregated level by `qty`
          - qty <= 0                            -> OrderBookError
          - keep self.orders, the qty map, and the heap consistent. Reuse
            _remove_from_level so the heap stays lazy.
        """
        raise NotImplementedError("task1: implement cancel (partial + full)")

    # ------------------------------------------------------------------ #
    # TASK 2 -- MODIFY (the priority question)
    # ------------------------------------------------------------------ #
    def modify(self, order_id: str, new_price: int, new_qty: int) -> None:
        """Change an order's price and/or quantity.

        TODO(task2): the subtlety the interviewer is probing is PRICE-TIME
        PRIORITY. Decide and implement:
          - price unchanged, qty down            -> keep time priority (in place)
          - price unchanged, qty up              -> typically LOSES priority on a
            real venue; for this baseline aggregated book, state your choice and
            be consistent
          - price changed                        -> re-queue: behaves like
            cancel-then-add at the new price (loses priority)
          - new_qty <= 0                         -> equivalent to a full cancel
        Be ready to say WHY each branch keeps or drops priority.
        """
        raise NotImplementedError("task2: implement modify")

    # ------------------------------------------------------------------ #
    # TASK 3 -- TOP OF BOOK derived quantities
    # ------------------------------------------------------------------ #
    def mid(self) -> float | None:
        """(best_bid + best_ask) / 2, or None if either side is empty.
        TODO(task3)."""
        raise NotImplementedError("task3: implement mid")

    def spread(self) -> int | None:
        """best_ask - best_bid, or None if either side is empty.
        TODO(task3)."""
        raise NotImplementedError("task3: implement spread")

    def volume_at_price(self, side: str, price: int) -> int:
        """Total resting qty at one price level (0 if none). O(1).
        TODO(task3)."""
        raise NotImplementedError("task3: implement volume_at_price")

    # ------------------------------------------------------------------ #
    # TASK 4 -- DEPTH / top-k levels
    # ------------------------------------------------------------------ #
    def top_k(self, side: str, k: int) -> list[tuple[int, int]]:
        """Return up to k best (price, total_qty) levels for `side`, best first.

        TODO(task4): the heap alone can't give you the k best in order without
        destroying it (and it holds duplicates/stale prices). Cleanest approach:
        derive the answer from the qty map -- it has exactly the live levels.
            bids: k largest prices, descending
            asks: k smallest prices, ascending
        Discuss the complexity: sorting the map is O(L log L). If asked for
        something better under heavy churn, that motivates task 8 (sorted
        structure). For now correctness first.
        """
        raise NotImplementedError("task4: implement top_k")

    # ------------------------------------------------------------------ #
    # TASK 6 -- VWAP for a target quantity (walk the levels)
    # ------------------------------------------------------------------ #
    def get_vwap(self, side: str, quantity: int) -> float | None:
        """Volume-weighted average price to fill `quantity` by sweeping `side`'s
        book from the best price inward.

        Which side? If a buyer wants to BUY `quantity`, they lift the ASK side,
        so get_vwap(ASK, q) walks asks low->high. Mirror for BID.

        TODO(task6):
          - walk levels best-first, accumulating qty*price until `quantity` is
            filled
          - if the book can't fill the full quantity -> return None (or decide
            to return the partial VWAP; state your choice)
          - return total_notional / quantity_filled
        Do NOT mutate the book here -- this is a quote, not an execution.
        """
        raise NotImplementedError("task6: implement get_vwap")

    # ------------------------------------------------------------------ #
    # TASK 7 -- MARKET ORDER execution (this one DOES mutate the book)
    # ------------------------------------------------------------------ #
    def execute_market_order(self, side: str, qty: int) -> list[tuple[int, int]]:
        """Execute a market order for `qty` on `side` (BID = a buy that consumes
        the ASK book; ASK = a sell that consumes the BID book -- mind the cross).

        TODO(task7):
          - sweep the opposite book best-first, filling against resting orders
          - return the fills as a list of (price, qty) prints
          - partially-filled resting orders must shrink correctly; fully-filled
            ones must be removed from self.orders AND the qty map
          - stop when qty is exhausted or the book is empty (partial fill)
        This is where price-TIME priority bites: within a level you must consume
        the OLDEST orders first. Think about what extra bookkeeping the
        aggregated qty map is missing for that, and mention it.
        """
        raise NotImplementedError("task7: implement execute_market_order")


# ---------------------------------------------------------------------------- #
# Driver: feed a stream of dict events (the format from the prompt).
# Implemented enough to run; extend as you add features.
# ---------------------------------------------------------------------------- #
def apply_event(book: OrderBook, ev: dict) -> None:
    t = ev["type"]
    if t == "ADD":
        book.add(ev["order_id"], ev["side"], ev["price"], ev["qty"])
    elif t == "CANCEL":
        book.cancel(ev["order_id"], ev.get("qty"))
    elif t == "MODIFY":
        book.modify(ev["order_id"], ev["new_price"], ev["new_qty"])
    else:
        raise OrderBookError(f"unknown event type: {t!r}")


def replay(events: list[dict]) -> OrderBook:
    book = OrderBook()
    for ev in events:
        apply_event(book, ev)
    return book


if __name__ == "__main__":
    sample = [
        {"type": "ADD", "order_id": "o1", "side": "B", "price": 100, "qty": 10},
        {"type": "ADD", "order_id": "o2", "side": "S", "price": 101, "qty": 5},
        {"type": "CANCEL", "order_id": "o1", "qty": 3},
    ]
    book = replay(sample)
    print("best_bid:", book.best_bid())
    print("best_ask:", book.best_ask())
    print("spread :", book.spread())
