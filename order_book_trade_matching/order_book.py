"""
Single-symbol limit order book + matching engine.
Price-time priority (FIFO). Integer prices (ticks). Deterministic.

Data structures:
  bids / asks : SortedDict[price -> PriceLevel]   (O(log P) level lookup)
  PriceLevel  : intrusive doubly linked list (FIFO)  (O(1) append / unlink)
  orders      : dict[order_id -> Order]              (O(1) lookup for cancel/modify)
"""
from __future__ import annotations
from dataclasses import dataclass
from enum import Enum
from typing import Optional, List, Iterator
from sortedcontainers import SortedDict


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


class OrderBook:
    def __init__(self, symbol: str):
        self.symbol = symbol
        # bids: highest price is best  -> peekitem(-1)
        # asks: lowest  price is best  -> peekitem(0)
        self.bids: SortedDict[int, PriceLevel] = SortedDict()
        self.asks: SortedDict[int, PriceLevel] = SortedDict()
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
        if self.bids:
            return self.bids.peekitem(-1)[0]
        return None

    def best_ask(self) -> Optional[int]:
        if self.asks:
            return self.asks.peekitem(0)[0]
        return None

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
            book = self.bids if order.side == Side.BUY else self.asks
            del book[level.price]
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
    def _opposite(self, side: Side) -> SortedDict:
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

        while order.quantity > 0 and opp:
            best_price = opp.peekitem(0)[0] if order.side == Side.BUY \
                else opp.peekitem(-1)[0]
            if not self._crosses(order.side, order.price, otype, best_price):
                break

            level: PriceLevel = opp[best_price]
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
                del opp[best_price]

        return trades

    def _can_fully_fill(self, side: Side, price: int, quantity: int) -> bool:
        """Check FOK feasibility without mutating the book."""
        opp = self._opposite(side)
        need = quantity
        if side == Side.BUY:
            it: Iterator = iter(opp.items())            # ascending asks
        else:
            it = iter(reversed(opp.items()))            # descending bids
        for lvl_price, level in it:
            crosses = lvl_price <= price if side == Side.BUY else lvl_price >= price
            if not crosses:
                break
            need -= level.total_qty
            if need <= 0:
                return True
        return need <= 0

    def _rest(self, order: Order) -> None:
        book = self.bids if order.side == Side.BUY else self.asks
        level = book.get(order.price)
        if level is None:
            level = PriceLevel(order.price)
            book[order.price] = level
        level.append(order)
        self.orders[order.order_id] = order

    # ---- introspection (for tests / market data snapshot) ------------------
    def depth(self, n: int = 5):
        bids = [(p, self.bids[p].total_qty)
                for p in reversed(self.bids.keys()[-n:])] if self.bids else []
        asks = [(p, self.asks[p].total_qty)
                for p in self.asks.keys()[:n]] if self.asks else []
        return {"bids": bids, "asks": asks}
