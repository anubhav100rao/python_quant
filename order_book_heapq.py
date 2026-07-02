"""
Single-symbol limit order book + matching engine.
Price-time priority (FIFO). Integer prices (ticks). Deterministic.

Same semantics as order_book_trade_matching/order_book.py, but with NO
sortedcontainers dependency. Instead each side uses:

  dict[price -> PriceLevel]   authoritative existence + O(1) level lookup
  binary heap of price keys   authoritative ordering (best price on top)

The heap uses LAZY DELETION: when a price level empties we drop it from the
dict but leave its (now stale) heap entry behind. Stale tops are skipped only
when we peek, so we never pay O(P) to delete from the middle of the heap.

Data structures:
  bids / asks : BookSide (dict + heap)              O(log P) best, O(1) lookup
  PriceLevel  : intrusive doubly linked list (FIFO) O(1) append / unlink
  orders      : dict[order_id -> Order]             O(1) lookup for cancel/modify

Heap key trick:
  asks -> min-heap on price          (best ask = lowest price = heap top)
  bids -> min-heap on -price         (best bid = highest price = heap top)
"""
from __future__ import annotations
import heapq
from dataclasses import dataclass
from enum import Enum
from typing import Optional, List


class Side(Enum):
    BUY = 1
    SELL = 2


class OrderType(Enum):
    LIMIT = 1
    MARKET = 2
    IOC = 3   # immediate-or-cancel
    FOK = 4   # fill-or-kill


@dataclass
class Trade:
    seq: int            # deterministic, monotonic trade id (for idempotency)
    symbol: str
    price: int
    quantity: int
    taker_id: int       # aggressing order
    maker_id: int       # resting order
    taker_side: Side

    def __repr__(self) -> str:
        return (f"Trade#{self.seq} {self.symbol} {self.quantity}@{self.price} "
                f"taker={self.taker_id}({self.taker_side.name}) maker={self.maker_id}")


class Order:
    """Intrusive node: prev/next link it into its PriceLevel's FIFO list."""
    __slots__ = ("order_id", "side", "price", "quantity", "seq",
                 "prev", "next", "level")

    def __init__(self, order_id: int, side: Side, price: int,
                 quantity: int, seq: int):
        self.order_id = order_id
        self.side = side
        self.price = price
        self.quantity = quantity      # REMAINING quantity
        self.seq = seq                # arrival sequence (time priority)
        self.prev: Optional[Order] = None
        self.next: Optional[Order] = None
        self.level: Optional[PriceLevel] = None


class PriceLevel:
    """FIFO queue of orders at one price, as an intrusive doubly linked list."""
    __slots__ = ("price", "head", "tail", "total_qty", "count")

    def __init__(self, price: int):
        self.price = price
        self.head: Optional[Order] = None   # oldest (front of queue)
        self.tail: Optional[Order] = None   # newest (back of queue)
        self.total_qty = 0
        self.count = 0

    def append(self, order: Order) -> None:
        order.level = self
        order.prev = self.tail
        order.next = None
        if self.tail is not None:
            self.tail.next = order
        else:
            self.head = order
        self.tail = order
        self.total_qty += order.quantity
        self.count += 1

    def unlink(self, order: Order) -> None:
        if order.prev is not None:
            order.prev.next = order.next
        else:
            self.head = order.next
        if order.next is not None:
            order.next.prev = order.prev
        else:
            self.tail = order.prev
        self.total_qty -= order.quantity
        self.count -= 1
        order.prev = order.next = order.level = None

    def is_empty(self) -> bool:
        return self.head is None


class BookSide:
    """
    One side of the book (all bids, or all asks).

    `levels` is the source of truth for which prices exist. `_heap` carries
    ordering and may hold STALE entries for prices that were removed (lazy
    deletion). `_in_heap` is the set of prices that currently have a (possibly
    stale) entry on the heap; it stops us from pushing duplicates when a price
    is recreated before its stale entry has been cleaned.
    """
    __slots__ = ("side", "is_bid", "levels", "_heap", "_in_heap")

    def __init__(self, side: Side):
        self.side = side
        self.is_bid = side == Side.BUY
        self.levels: dict[int, PriceLevel] = {}
        self._heap: List[int] = []        # heap of price keys
        self._in_heap: set[int] = set()   # prices with a live-or-stale heap entry

    # heap key: bids invert so the highest price sorts to the top
    def _key(self, price: int) -> int:
        return -price if self.is_bid else price

    def get_or_create(self, price: int) -> PriceLevel:
        level = self.levels.get(price)
        if level is None:
            level = PriceLevel(price)
            self.levels[price] = level
            if price not in self._in_heap:
                heapq.heappush(self._heap, self._key(price))
                self._in_heap.add(price)
        return level

    def remove_level(self, price: int) -> None:
        """Level emptied: drop from dict, leave heap entry for lazy cleanup."""
        self.levels.pop(price, None)

    def _clean(self) -> None:
        """Pop stale tops until the heap top is a live, non-empty level."""
        heap = self._heap
        while heap:
            price = -heap[0] if self.is_bid else heap[0]
            level = self.levels.get(price)
            if level is None or level.is_empty():
                heapq.heappop(heap)
                self._in_heap.discard(price)
            else:
                return

    def best_price(self) -> Optional[int]:
        self._clean()
        if not self._heap:
            return None
        return -self._heap[0] if self.is_bid else self._heap[0]

    def best_level(self) -> Optional[PriceLevel]:
        price = self.best_price()
        return self.levels[price] if price is not None else None

    # --- dict-like surface so callers can do `book.asks[price]` etc. ----------
    def __getitem__(self, price: int) -> PriceLevel:
        return self.levels[price]

    def get(self, price: int) -> Optional[PriceLevel]:
        return self.levels.get(price)

    def __contains__(self, price: int) -> bool:
        return price in self.levels

    def __bool__(self) -> bool:
        self._clean()
        return bool(self._heap)

    def sorted_prices(self) -> List[int]:
        """All live prices, best-first. O(P log P) — for introspection only."""
        return sorted(self.levels, reverse=self.is_bid)


class OrderBook:
    def __init__(self, symbol: str):
        self.symbol = symbol
        # bids: highest price is best;  asks: lowest price is best
        self.bids = BookSide(Side.BUY)
        self.asks = BookSide(Side.SELL)
        self.orders: dict[int, Order] = {}
        # global monotonic sequence (assigned by sequencer)
        self._seq = 0
        self._trade_seq = 0    # monotonic trade id

    # ---- sequencing --------------------------------------------------------
    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _next_trade_seq(self) -> int:
        self._trade_seq += 1
        return self._trade_seq

    # ---- top of book -------------------------------------------------------
    def best_bid(self) -> Optional[int]:
        return self.bids.best_price()

    def best_ask(self) -> Optional[int]:
        return self.asks.best_price()

    # ---- public API --------------------------------------------------------
    def submit(self, order_id: int, side: Side, price: int, quantity: int,
               order_type: OrderType = OrderType.LIMIT) -> List[Trade]:
        assert quantity > 0
        seq = self._next_seq()
        order = Order(order_id, side, price, quantity, seq)

        # FOK: only proceed if fully fillable up front
        if order_type == OrderType.FOK and not self._can_fully_fill(side, price, quantity):
            return []   # killed, nothing happens

        trades = self._match(order, order_type)

        # Resting decision
        if order.quantity > 0:
            if order_type in (OrderType.MARKET, OrderType.IOC, OrderType.FOK):
                pass  # remainder is cancelled, never rests
            else:
                self._rest(order)
        return trades

    def cancel(self, order_id: int) -> bool:
        order = self.orders.pop(order_id, None)
        if order is None:
            return False
        level = order.level
        level.unlink(order)
        if level.is_empty():
            side = self.bids if order.side == Side.BUY else self.asks
            side.remove_level(level.price)
        return True

    def modify(self, order_id: int, new_price: int, new_quantity: int) -> List[Trade]:
        """
        Cancel + re-add semantics.
        Priority preserved ONLY for a pure quantity *decrease* at same price.
        Any price change or quantity increase loses time priority and
        may cross the book (re-matched).
        """
        old = self.orders.get(order_id)
        if old is None:
            return []

        same_price = (new_price == old.price)
        qty_decrease = (new_quantity < old.quantity)

        if same_price and qty_decrease and new_quantity > 0:
            # in-place down-size, keep queue position
            old.level.total_qty -= (old.quantity - new_quantity)
            old.quantity = new_quantity
            return []

        # otherwise: full cancel + new submit (loses priority, can re-cross)
        side = old.side
        self.cancel(order_id)
        if new_quantity <= 0:
            return []
        return self.submit(order_id, side, new_price, new_quantity, OrderType.LIMIT)

    # ---- matching ----------------------------------------------------------
    def _opposite(self, side: Side) -> BookSide:
        return self.asks if side == Side.BUY else self.bids

    def _crosses(self, side: Side, price: int, otype: OrderType,
                 best: Optional[int]) -> bool:
        if best is None:
            return False
        if otype == OrderType.MARKET:
            return True   # market crosses anything available
        if side == Side.BUY:
            return best <= price       # buy matches while best_ask <= buy_price
        return best >= price           # sell matches while best_bid >= sell_price

    def _match(self, order: Order, otype: OrderType) -> List[Trade]:
        trades: List[Trade] = []
        opp = self._opposite(order.side)

        while order.quantity > 0:
            best_price = opp.best_price()
            if not self._crosses(order.side, order.price, otype, best_price):
                break

            level = opp.levels[best_price]
            # walk FIFO queue at this level (oldest first)
            while order.quantity > 0 and level.head is not None:
                maker = level.head
                fill = min(order.quantity, maker.quantity)

                trades.append(Trade(
                    seq=self._next_trade_seq(),
                    symbol=self.symbol,
                    # trade at resting (maker) price
                    price=maker.price,
                    quantity=fill,
                    taker_id=order.order_id,
                    maker_id=maker.order_id,
                    taker_side=order.side,
                ))

                order.quantity -= fill
                maker.quantity -= fill
                level.total_qty -= fill

                if maker.quantity == 0:
                    level.unlink(maker)          # O(1)
                    del self.orders[maker.order_id]
                # else: maker partially filled, stays at front (keeps priority)

            if level.is_empty():
                opp.remove_level(best_price)     # lazy: heap entry left behind

        return trades

    def _can_fully_fill(self, side: Side, price: int, quantity: int) -> bool:
        """
        FOK feasibility without mutating the book.

        Feasibility is purely a *sum*: we could fill `quantity` iff the total
        resting quantity across all crossing price levels is >= quantity. Order
        is irrelevant for the boolean, so we iterate the (unordered) dict and
        avoid any sorted walk.
        """
        opp = self._opposite(side)
        need = quantity
        for lvl_price, level in opp.levels.items():
            crosses = lvl_price <= price if side == Side.BUY else lvl_price >= price
            if crosses:
                need -= level.total_qty
                if need <= 0:
                    return True
        return need <= 0

    def _rest(self, order: Order) -> None:
        side = self.bids if order.side == Side.BUY else self.asks
        level = side.get_or_create(order.price)
        level.append(order)
        self.orders[order.order_id] = order

    # ---- introspection (for tests / market data snapshot) ------------------
    def depth(self, n: int = 5):
        bids = [(p, self.bids[p].total_qty) for p in self.bids.sorted_prices()[:n]]
        asks = [(p, self.asks[p].total_qty) for p in self.asks.sorted_prices()[:n]]
        return {"bids": bids, "asks": asks}


# ---------------------------------------------------------------------------
# Self-test: mirrors order_book_trade_matching/test_order_book.py so we can
# confirm behavioural parity with the sortedcontainers version.
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    def test_basic_match():
        b = OrderBook("TEST")
        assert b.submit(1, Side.SELL, 101, 10) == []
        assert b.submit(2, Side.SELL, 102, 5) == []
        assert b.best_ask() == 101
        trades = b.submit(3, Side.BUY, 102, 12)
        assert len(trades) == 2, trades
        assert trades[0].price == 101 and trades[0].quantity == 10
        assert trades[1].price == 102 and trades[1].quantity == 2
        assert b.best_ask() == 102
        assert b.asks[102].total_qty == 3
        assert b.best_bid() is None
        print("test_basic_match OK")

    def test_price_time_priority():
        b = OrderBook("TEST")
        b.submit(1, Side.BUY, 100, 5)
        b.submit(2, Side.BUY, 100, 5)
        trades = b.submit(3, Side.SELL, 100, 6)
        assert trades[0].maker_id == 1 and trades[0].quantity == 5
        assert trades[1].maker_id == 2 and trades[1].quantity == 1
        assert b.bids[100].total_qty == 4
        print("test_price_time_priority OK")

    def test_cancel_o1():
        b = OrderBook("TEST")
        b.submit(1, Side.BUY, 100, 5)
        b.submit(2, Side.BUY, 100, 5)
        assert b.cancel(1) is True
        assert b.cancel(999) is False
        trades = b.submit(3, Side.SELL, 100, 3)
        assert trades[0].maker_id == 2
        print("test_cancel_o1 OK")

    def test_cancel_empties_level_lazy():
        # cancel the only order at a price, then re-create that price.
        # Exercises lazy deletion: stale heap entry must not resurrect the level.
        b = OrderBook("TEST")
        b.submit(1, Side.BUY, 100, 5)
        assert b.cancel(1) is True
        assert b.best_bid() is None              # stale heap entry skipped
        b.submit(2, Side.BUY, 99, 7)             # different price
        assert b.best_bid() == 99
        b.submit(3, Side.BUY, 100, 4)            # recreate price 100 (was stale)
        assert b.best_bid() == 100
        assert b.bids[100].total_qty == 4
        print("test_cancel_empties_level_lazy OK")

    def test_modify_keeps_priority_on_decrease():
        b = OrderBook("TEST")
        b.submit(1, Side.BUY, 100, 10)
        b.submit(2, Side.BUY, 100, 10)
        b.modify(1, 100, 4)
        trades = b.submit(3, Side.SELL, 100, 5)
        assert trades[0].maker_id == 1 and trades[0].quantity == 4
        assert trades[1].maker_id == 2 and trades[1].quantity == 1
        print("test_modify_keeps_priority_on_decrease OK")

    def test_modify_price_loses_priority():
        b = OrderBook("TEST")
        b.submit(1, Side.BUY, 100, 10)
        b.submit(2, Side.BUY, 100, 10)
        b.modify(1, 100, 10)
        trades = b.submit(3, Side.SELL, 100, 11)
        assert trades[0].maker_id == 2
        assert trades[1].maker_id == 1
        print("test_modify_price_loses_priority OK")

    def test_market_order():
        b = OrderBook("TEST")
        b.submit(1, Side.SELL, 101, 3)
        b.submit(2, Side.SELL, 103, 3)
        trades = b.submit(3, Side.BUY, 0, 4, OrderType.MARKET)
        assert trades[0].price == 101 and trades[0].quantity == 3
        assert trades[1].price == 103 and trades[1].quantity == 1
        assert b.best_bid() is None
        print("test_market_order OK")

    def test_ioc():
        b = OrderBook("TEST")
        b.submit(1, Side.SELL, 101, 3)
        trades = b.submit(2, Side.BUY, 101, 10, OrderType.IOC)
        assert trades[0].quantity == 3
        assert b.best_bid() is None
        print("test_ioc OK")

    def test_fok_kills():
        b = OrderBook("TEST")
        b.submit(1, Side.SELL, 101, 3)
        trades = b.submit(2, Side.BUY, 101, 10, OrderType.FOK)
        assert trades == []
        assert b.best_ask() == 101 and b.asks[101].total_qty == 3
        print("test_fok_kills OK")

    def test_fok_fills():
        b = OrderBook("TEST")
        b.submit(1, Side.SELL, 101, 3)
        b.submit(2, Side.SELL, 102, 8)
        trades = b.submit(3, Side.BUY, 102, 10, OrderType.FOK)
        assert sum(t.quantity for t in trades) == 10
        print("test_fok_fills OK")

    def test_depth_ordering():
        b = OrderBook("TEST")
        for px in (100, 98, 99, 101):
            b.submit(px, Side.BUY, px, 1)
        for px in (105, 103, 104):
            b.submit(px, Side.SELL, px, 1)
        d = b.depth()
        assert [p for p, _ in d["bids"]] == [101, 100, 99, 98], d
        assert [p for p, _ in d["asks"]] == [103, 104, 105], d
        print("test_depth_ordering OK")

    def test_determinism_replay():
        events = [
            (1, Side.BUY, 100, 5, OrderType.LIMIT),
            (2, Side.SELL, 101, 5, OrderType.LIMIT),
            (3, Side.BUY, 101, 3, OrderType.LIMIT),
            (4, Side.SELL, 100, 2, OrderType.LIMIT),
        ]

        def run():
            bk = OrderBook("TEST")
            out = []
            for oid, side, px, qty, ot in events:
                out.extend(bk.submit(oid, side, px, qty, ot))
            return [(t.seq, t.price, t.quantity, t.taker_id, t.maker_id) for t in out]

        assert run() == run(), "non-deterministic!"
        print("test_determinism_replay OK")

    test_basic_match()
    test_price_time_priority()
    test_cancel_o1()
    test_cancel_empties_level_lazy()
    test_modify_keeps_priority_on_decrease()
    test_modify_price_loses_priority()
    test_market_order()
    test_ioc()
    test_fok_kills()
    test_fok_fills()
    test_depth_ordering()
    test_determinism_replay()
    print("\nALL TESTS PASSED")
