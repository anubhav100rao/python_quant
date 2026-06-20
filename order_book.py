"""
A price-time priority limit order book (storage only, no matching).

Commands:
    ADD     order_id side price quantity
    CANCEL  order_id
    MODIFY  order_id new_price new_quantity
    BEST_BID / BEST_ASK   -> (best price, total qty resting at that price)

For the version with a matching engine (partial fills, market orders, trades),
see matching_engine.py.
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

    def add_order(
        self, order_id: int, side: Side, price: Decimal, quantity: Decimal
    ) -> bool:
        if order_id in self.orders or quantity <= 0 or price <= 0:
            return False

        order = Order(order_id, side, price, quantity, seq=next(self._seq))
        self.orders[order_id] = order

        book = self._book(side)
        level = book.get(price)
        if level is None:
            level = book[price] = PriceLevel()
        level.add(order)
        return True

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
    ) -> bool:
        order = self.orders.get(order_id)
        if order is None:
            return False

        if new_quantity <= 0:
            return self.cancel_order(order_id)

        if order.price == new_price:
            # Same price: keep time priority, adjust the level's running total.
            level = self._book(order.side)[order.price]
            level.total_qty += new_quantity - order.quantity
            order.quantity = new_quantity
            return True

        # Price change: re-queue at the back of the new level (loses priority).
        side = order.side
        self.cancel_order(order_id)
        return self.add_order(order_id, side, new_price, new_quantity)

    @staticmethod
    def _best(book: SortedDict) -> tuple[Decimal, Decimal] | None:
        if not book:
            return None
        best_price = book.keys()[0]
        return best_price, book[best_price].total_qty

    def get_best_bid(self) -> tuple[Decimal, Decimal] | None:
        return self._best(self.buy_orders)

    def get_best_ask(self) -> tuple[Decimal, Decimal] | None:
        return self._best(self.sell_orders)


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
            ok = book.add_order(order_id, side, Decimal(parts[3]), Decimal(parts[4]))
            print(f"Added Order {order_id}" if ok else f"Rejected ADD {order_id}")

        elif action == "CANCEL":
            order_id = int(parts[1])
            ok = book.cancel_order(order_id)
            print(f"Cancelled Order {order_id}" if ok else f"Unknown Order {order_id}")

        elif action == "MODIFY":
            order_id = int(parts[1])
            ok = book.modify_order(order_id, Decimal(parts[2]), Decimal(parts[3]))
            print(f"Modified Order {order_id}" if ok else f"Unknown Order {order_id}")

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
        "MODIFY 1 101.50 20",
        "BEST_BID",
        "CANCEL 2",
        "BEST_BID",
    ]
    execute_commands(script)
