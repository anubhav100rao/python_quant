"""
A price-time priority limit order book with a matching engine.

Commands:
    ADD     order_id side price quantity   -> limit order (matches, rests remainder)
    MARKET  order_id side quantity         -> market order (matches, discards remainder)
    CANCEL  order_id
    MODIFY  order_id new_price new_quantity
    BEST_BID / BEST_ASK                    -> (best price, total qty at that price)

Supported queries / behaviours:
    - best price only                (best_bid_price / best_ask_price)
    - best order                     (best_bid_order / best_ask_order)
    - FIFO priority at same price     (Order.seq drives ordering within a level)
    - total quantity at best price    (PriceLevel.total_qty, kept O(1))
    - partial fills                   (matching reduces resting order in place)
    - market orders                  (add_market_order)
    - trade matching                 (price-time priority crossing)
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from decimal import Decimal
from enum import IntEnum

from sortedcontainers import SortedDict, SortedList


class Side(IntEnum):
    BUY = 0
    SELL = 1

    @property
    def opposite(self) -> "Side":
        return Side.SELL if self is Side.BUY else Side.BUY


@dataclass(slots=True)
class Order:
    order_id: int
    side: Side
    price: Decimal
    quantity: Decimal
    # Monotonic arrival sequence: gives FIFO time priority within a price level
    # without assuming order_ids themselves arrive in increasing order.
    seq: int = field(default=0)

    def __lt__(self, other: "Order") -> bool:
        return self.seq < other.seq


@dataclass(slots=True)
class Trade:
    """A single fill produced by matching an incoming (taker) order against a
    resting (maker) order. The trade always executes at the resting order's
    price — the maker set the price first, so it gets price priority."""

    taker_id: int
    maker_id: int
    price: Decimal
    quantity: Decimal


@dataclass(slots=True)
class PriceLevel:
    """All resting orders at one price, in arrival (FIFO) order, plus a running
    total so 'total quantity at this price' is O(1) rather than O(level size)."""

    orders: SortedList = field(default_factory=SortedList)
    total_qty: Decimal = Decimal(0)

    def add(self, order: Order) -> None:
        self.orders.add(order)
        self.total_qty += order.quantity

    def remove(self, order: Order) -> None:
        self.orders.remove(order)
        self.total_qty -= order.quantity

    def front(self) -> Order:
        """The order with FIFO priority (earliest arrival) at this price."""
        return self.orders[0]

    def reduce_front(self, qty: Decimal) -> None:
        """Apply a partial fill to the front order; pop it if fully filled."""
        head = self.orders[0]
        head.quantity -= qty
        self.total_qty -= qty
        if head.quantity == 0:
            self.orders.pop(0)

    def __len__(self) -> int:
        return len(self.orders)


class OrderBook:
    def __init__(self) -> None:
        self.orders: dict[int, Order] = {}
        # Bids sorted high -> low so keys()[0] is the best (highest) bid.
        self.buy_orders: SortedDict = SortedDict(lambda price: -price)
        # Asks sorted low -> high so keys()[0] is the best (lowest) ask.
        self.sell_orders: SortedDict = SortedDict()
        self._seq = itertools.count()

    def _book(self, side: Side) -> SortedDict:
        return self.buy_orders if side == Side.BUY else self.sell_orders

    # ------------------------------------------------------------------ #
    # Matching engine
    # ------------------------------------------------------------------ #
    def _crosses(self, side: Side, taker_price: Decimal | None, best: Decimal) -> bool:
        """Does an incoming order cross the opposite side's best price?
        A market order (taker_price is None) always crosses available liquidity."""
        if taker_price is None:
            return True
        return taker_price >= best if side == Side.BUY else taker_price <= best

    def _match(self, taker: Order, taker_price: Decimal | None) -> list[Trade]:
        """Walk the opposite side from the best price inward, generating fills
        until the taker is exhausted or no more orders cross. Supports partial
        fills on both the taker and the resting maker side."""
        trades: list[Trade] = []
        opposite = self._book(taker.side.opposite)

        while taker.quantity > 0 and opposite:
            best_price = opposite.keys()[0]
            if not self._crosses(taker.side, taker_price, best_price):
                break  # best resting price no longer satisfies a limit taker

            level = opposite[best_price]
            # Sweep this price level in FIFO order before moving to the next.
            while taker.quantity > 0 and len(level) > 0:
                maker = level.front()
                fill_qty = min(taker.quantity, maker.quantity)

                trades.append(
                    Trade(taker.order_id, maker.order_id, best_price, fill_qty)
                )
                taker.quantity -= fill_qty
                level.reduce_front(fill_qty)  # partial or full fill of the maker
                if maker.quantity == 0:
                    del self.orders[maker.order_id]

            if len(level) == 0:
                del opposite[best_price]

        return trades

    # ------------------------------------------------------------------ #
    # Order entry
    # ------------------------------------------------------------------ #
    def add_limit_order(
        self, order_id: int, side: Side, price: Decimal, quantity: Decimal
    ) -> list[Trade]:
        """Match against the opposite side, then rest any unfilled remainder."""
        if order_id in self.orders or quantity <= 0 or price <= 0:
            return []

        taker = Order(order_id, side, price, quantity, seq=next(self._seq))
        trades = self._match(taker, price)

        if taker.quantity > 0:  # remainder joins the book at the back of its level
            self.orders[order_id] = taker
            book = self._book(side)
            level = book.get(price)
            if level is None:
                level = book[price] = PriceLevel()
            level.add(taker)
        return trades

    def add_market_order(
        self, order_id: int, side: Side, quantity: Decimal
    ) -> list[Trade]:
        """Match against whatever liquidity exists at any price. A market order
        never rests — any unfilled remainder is simply discarded."""
        if quantity <= 0:
            return []
        taker = Order(order_id, side, Decimal(0), quantity, seq=next(self._seq))
        return self._match(taker, taker_price=None)

    # Backwards-compatible alias for the storage-only API in order_book.py.
    def add_order(
        self, order_id: int, side: Side, price: Decimal, quantity: Decimal
    ) -> list[Trade]:
        return self.add_limit_order(order_id, side, price, quantity)

    def cancel_order(self, order_id: int) -> bool:
        order = self.orders.pop(order_id, None)
        if order is None:
            return False
        book = self._book(order.side)
        level = book[order.price]
        level.remove(order)
        if len(level) == 0:
            del book[order.price]
        return True

    def modify_order(
        self, order_id: int, new_price: Decimal, new_quantity: Decimal
    ) -> list[Trade]:
        """Cancel + re-enter. A price change (or size increase) loses time
        priority and may now cross, so it goes back through matching."""
        order = self.orders.get(order_id)
        if order is None:
            return []
        if new_quantity <= 0:
            self.cancel_order(order_id)
            return []

        if order.price == new_price and new_quantity <= order.quantity:
            # Pure size reduction at same price: keep FIFO priority, adjust total.
            level = self._book(order.side)[order.price]
            level.total_qty += new_quantity - order.quantity
            order.quantity = new_quantity
            return []

        side = order.side
        self.cancel_order(order_id)
        return self.add_limit_order(order_id, side, new_price, new_quantity)

    # ------------------------------------------------------------------ #
    # Top-of-book queries
    # ------------------------------------------------------------------ #
    def best_bid_price(self) -> Decimal | None:
        return self.buy_orders.keys()[0] if self.buy_orders else None

    def best_ask_price(self) -> Decimal | None:
        return self.sell_orders.keys()[0] if self.sell_orders else None

    def best_bid_order(self) -> Order | None:
        """The single order with top priority on the bid (best price, FIFO)."""
        price = self.best_bid_price()
        return self.buy_orders[price].front() if price is not None else None

    def best_ask_order(self) -> Order | None:
        price = self.best_ask_price()
        return self.sell_orders[price].front() if price is not None else None

    @staticmethod
    def _best(book: SortedDict) -> tuple[Decimal, Decimal] | None:
        if not book:
            return None
        best_price = book.keys()[0]
        return best_price, book[best_price].total_qty

    def get_best_bid(self) -> tuple[Decimal, Decimal] | None:
        """(best bid price, total quantity resting at that price)."""
        return self._best(self.buy_orders)

    def get_best_ask(self) -> tuple[Decimal, Decimal] | None:
        return self._best(self.sell_orders)


def _print_trades(trades: list[Trade]) -> None:
    for t in trades:
        print(f"  TRADE: {t.quantity} @ {t.price} (taker={t.taker_id}, maker={t.maker_id})")


def execute_commands(commands: list[str]) -> None:
    book = OrderBook()

    for cmd_str in commands:
        parts = cmd_str.split()
        if not parts:
            continue
        action = parts[0]

        if action == "ADD":
            order_id = int(parts[1])
            side = Side.BUY if parts[2].upper() == "BUY" else Side.SELL
            trades = book.add_limit_order(
                order_id, side, Decimal(parts[3]), Decimal(parts[4])
            )
            print(f"Added Order {order_id}")
            _print_trades(trades)

        elif action == "MARKET":
            order_id = int(parts[1])
            side = Side.BUY if parts[2].upper() == "BUY" else Side.SELL
            trades = book.add_market_order(order_id, side, Decimal(parts[3]))
            print(f"Market Order {order_id}")
            _print_trades(trades)

        elif action == "CANCEL":
            order_id = int(parts[1])
            ok = book.cancel_order(order_id)
            print(f"Cancelled Order {order_id}" if ok else f"Unknown Order {order_id}")

        elif action == "MODIFY":
            order_id = int(parts[1])
            trades = book.modify_order(order_id, Decimal(parts[2]), Decimal(parts[3]))
            print(f"Modified Order {order_id}")
            _print_trades(trades)

        elif action == "BEST_BID":
            res = book.get_best_bid()
            print(f"BEST_BID: Price={res[0]}, Total_Qty={res[1]}" if res else "BEST_BID: None")

        elif action == "BEST_ASK":
            res = book.get_best_ask()
            print(f"BEST_ASK: Price={res[0]}, Total_Qty={res[1]}" if res else "BEST_ASK: None")


if __name__ == "__main__":
    script = [
        "ADD 1 BUY 100.50 10",
        "ADD 2 BUY 101.00 5",
        "ADD 3 SELL 102.25 15",
        "BEST_BID",
        "BEST_ASK",
        # Aggressive sell limit crossing both bids: partial fills, FIFO order.
        "ADD 4 SELL 100.00 12",   # fills 5 @101.00 (order 2), then 7 @100.50 (order 1)
        "BEST_BID",               # order 1 has 3 left @100.50
        "BEST_ASK",               # order 4 fully filled, no new ask
        # Market buy sweeps the resting ask.
        "MARKET 5 BUY 10",        # fills 10 @102.25 (order 3)
        "BEST_ASK",               # order 3 has 5 left
    ]
    execute_commands(script)
