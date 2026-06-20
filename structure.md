# IMC Quantitative Python Developer LLD Cheat Sheet: Datatypes, Classes, Enums, and Methods

## Goal

In IMC-style Python LLD interviews, you should be able to design clean, practical classes for trading/research systems such as:

```text id="bdq0aw"
Order
Trade
Quote
Bar
Position
Portfolio
OrderBook
RiskEngine
BacktestEngine
FeatureCalculator
MarketDataProcessor
ExecutionReportValidator
```

The interviewer is not expecting enterprise-level overengineering.

They are looking for:

```text id="zb09xb"
clean domain modeling
correct data ownership
clear APIs
good use of dataclasses/enums
simple but extensible class design
Pythonic implementation
correct invariants
testable methods
```

---

# 1. Core Principle: Model Nouns as Data, Verbs as Services

In LLD, separate:

```text id="fg2s9i"
Data objects    -> Order, Trade, Quote, Bar, Position
State objects   -> OrderBook, Portfolio, RollingWindow
Service objects -> RiskEngine, BacktestEngine, ReconciliationEngine
```

Good mental model:

```text id="hxw2qq"
Order is data.
OrderBook owns active order state.
MatchingEngine applies matching logic.
RiskEngine validates orders.
Portfolio owns positions and PnL.
BacktestEngine orchestrates the simulation.
```

Avoid putting everything inside one giant class.

---

# 2. When to Use Dataclass

Use `@dataclass` for objects that mostly store data.

Good candidates:

```text id="g7j0sf"
Order
Trade
Quote
ExecutionReport
Bar
Position
Fill
Signal
MarketDataEvent
OptionContract
RiskLimit
ValidationError
```

Example:

```python id="wppazv"
from dataclasses import dataclass

@dataclass
class Trade:
    trade_id: str
    symbol: str
    side: str
    price: float
    quantity: int
    timestamp: int
```

Why use dataclass?

```text id="0adfbf"
less boilerplate
auto __init__
auto __repr__
auto equality comparison
clear field definitions
good for interview readability
```

Interview phrase:

```text id="2hbtja"
I’ll use dataclasses for domain records because they are mostly containers with light validation and make the code easier to read.
```

---

# 3. Dataclass Options You Should Know

## Basic Dataclass

```python id="khms86"
from dataclasses import dataclass

@dataclass
class Quote:
    symbol: str
    bid: float
    ask: float
    bid_qty: int
    ask_qty: int
    timestamp: int
```

---

## Frozen Dataclass

Use when object should be immutable.

```python id="89vr1l"
from dataclasses import dataclass

@dataclass(frozen=True)
class OptionContract:
    underlying: str
    expiry: str
    strike: float
    option_type: str
```

Use for:

```text id="ao5km5"
keys
contracts
identifiers
config objects
objects stored in sets/dicts
```

Interview phrase:

```text id="vrs5hx"
I’ll make OptionContract frozen because a contract identity should not change after creation, and this also makes it hashable.
```

---

## Ordered Dataclass

Use if objects need natural ordering.

```python id="2sbsp2"
from dataclasses import dataclass

@dataclass(order=True)
class ScheduledTask:
    run_at: int
    priority: int
    task_id: str
```

Useful for heap entries, but be careful.

Better interview-safe approach:

```python id="ss8x0h"
heapq.heappush(heap, (run_at, priority, task_id))
```

Why?

```text id="frkc58"
Tuple ordering is explicit.
Dataclass ordering can accidentally compare fields you did not intend.
```

---

## Slots Dataclass

Use for memory efficiency if there are many objects.

```python id="i167rn"
from dataclasses import dataclass

@dataclass(slots=True)
class Order:
    order_id: str
    symbol: str
    side: str
    price: float
    quantity: int
    timestamp: int
```

Interview phrase:

```text id="ht7qzc"
If we create millions of small objects, slots can reduce per-object memory overhead by avoiding a per-instance __dict__.
```

Do not overuse unless memory matters.

---

## Field Defaults

```python id="6104lk"
from dataclasses import dataclass, field

@dataclass
class OrderBook:
    symbol: str
    orders: dict = field(default_factory=dict)
```

Important:

```text id="6dlnko"
Never use mutable defaults like orders = {} directly.
Use field(default_factory=dict).
```

Bad:

```python id="zqlwgq"
@dataclass
class Bad:
    values: list = []
```

Good:

```python id="6grmys"
@dataclass
class Good:
    values: list = field(default_factory=list)
```

---

## `__post_init__` for Validation

Use `__post_init__` to validate fields after dataclass initialization.

```python id="e1a34a"
from dataclasses import dataclass

@dataclass
class Order:
    order_id: str
    symbol: str
    side: str
    price: float
    quantity: int
    timestamp: int

    def __post_init__(self):
        if self.price <= 0:
            raise ValueError("price must be positive")
        if self.quantity <= 0:
            raise ValueError("quantity must be positive")
        if self.side not in {"BUY", "SELL"}:
            raise ValueError("invalid side")
```

Interview phrase:

```text id="ztycjo"
I’ll validate core invariants close to the data object so invalid orders are rejected early.
```

---

# 4. Enums for Domain Safety

Use enums when a field has a fixed set of values.

Examples:

```text id="uvfbp7"
Side: BUY / SELL
OrderType: MARKET / LIMIT
OrderStatus: NEW / ACKED / FILLED / CANCELLED
EventType: QUOTE / TRADE / ORDER
TimeInForce: DAY / IOC / FOK
OptionType: CALL / PUT
```

## Basic Enum

```python id="3x21p7"
from enum import Enum

class Side(Enum):
    BUY = "BUY"
    SELL = "SELL"
```

Usage:

```python id="2gsinb"
side = Side.BUY

if side == Side.BUY:
    ...
```

---

## Enum with Helper Methods

```python id="7dt4q1"
from enum import Enum

class Side(Enum):
    BUY = "BUY"
    SELL = "SELL"

    def opposite(self):
        return Side.SELL if self == Side.BUY else Side.BUY

    def price_priority(self, price: float):
        return -price if self == Side.BUY else price
```

Useful phrase:

```text id="jak7vd"
Enums reduce bugs from string typos and make state transitions more explicit.
```

---

## Order Status Enum

```python id="jk71op"
from enum import Enum

class OrderStatus(Enum):
    NEW = "NEW"
    ACKED = "ACKED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCEL_PENDING = "CANCEL_PENDING"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"

    @property
    def is_terminal(self):
        return self in {
            OrderStatus.FILLED,
            OrderStatus.CANCELLED,
            OrderStatus.REJECTED,
        }
```

Must remember:

```text id="r9pk92"
Terminal states should not transition further.
```

---

## Order Type Enum

```python id="ket83k"
from enum import Enum

class OrderType(Enum):
    LIMIT = "LIMIT"
    MARKET = "MARKET"
```

---

## Time In Force Enum

```python id="6e2g0a"
from enum import Enum

class TimeInForce(Enum):
    DAY = "DAY"
    IOC = "IOC"
    FOK = "FOK"
```

Meanings:

```text id="igyu6r"
DAY -> can rest on book
IOC -> immediate-or-cancel; unfilled remainder cancelled
FOK -> fill-or-kill; must fully fill immediately or cancel
```

---

# 5. Core Trading Datatypes

## 5.1 Order

Represents a client/order request.

```python id="sm59zw"
from dataclasses import dataclass
from enum import Enum

class Side(Enum):
    BUY = "BUY"
    SELL = "SELL"

class OrderType(Enum):
    LIMIT = "LIMIT"
    MARKET = "MARKET"

@dataclass(slots=True)
class Order:
    order_id: str
    symbol: str
    side: Side
    quantity: int
    timestamp: int
    order_type: OrderType = OrderType.LIMIT
    price: float | None = None
    remaining_quantity: int | None = None

    def __post_init__(self):
        if self.quantity <= 0:
            raise ValueError("quantity must be positive")

        if self.order_type == OrderType.LIMIT and self.price is None:
            raise ValueError("limit order must have price")

        if self.price is not None and self.price <= 0:
            raise ValueError("price must be positive")

        if self.remaining_quantity is None:
            self.remaining_quantity = self.quantity

    @property
    def is_filled(self):
        return self.remaining_quantity == 0

    def apply_fill(self, fill_qty: int):
        if fill_qty <= 0:
            raise ValueError("fill quantity must be positive")
        if fill_qty > self.remaining_quantity:
            raise ValueError("cannot fill more than remaining quantity")

        self.remaining_quantity -= fill_qty
```

Must talk about:

```text id="0yyi46"
order_id uniquely identifies order
remaining_quantity changes after fills
original quantity should remain unchanged
market order may not have price
limit order must have price
```

---

## 5.2 Trade

Represents an executed transaction.

```python id="titwzz"
from dataclasses import dataclass

@dataclass(frozen=True, slots=True)
class Trade:
    trade_id: str
    symbol: str
    buyer_order_id: str
    seller_order_id: str
    price: float
    quantity: int
    timestamp: int

    def notional(self):
        return self.price * self.quantity
```

Must talk about:

```text id="7y4u8t"
Trade is immutable once created.
It represents execution, not intent.
```

---

## 5.3 Quote

Represents best bid/ask or venue quote.

```python id="9vlu2s"
from dataclasses import dataclass

@dataclass(frozen=True, slots=True)
class Quote:
    symbol: str
    bid: float
    ask: float
    bid_qty: int
    ask_qty: int
    timestamp: int
    venue: str | None = None

    def __post_init__(self):
        if self.bid <= 0 or self.ask <= 0:
            raise ValueError("prices must be positive")
        if self.bid > self.ask:
            raise ValueError("crossed market")
        if self.bid_qty < 0 or self.ask_qty < 0:
            raise ValueError("quantities cannot be negative")

    @property
    def mid(self):
        return (self.bid + self.ask) / 2.0

    @property
    def spread(self):
        return self.ask - self.bid
```

Must talk about:

```text id="13359o"
mid price = (bid + ask) / 2
spread = ask - bid
crossed market means bid > ask
locked market means bid == ask
```

---

## 5.4 Bar / Candle

Represents OHLCV aggregation.

```python id="5qqvsm"
from dataclasses import dataclass

@dataclass(slots=True)
class Bar:
    symbol: str
    start_time: int
    end_time: int
    open: float
    high: float
    low: float
    close: float
    volume: int = 0
    dollar_volume: float = 0.0
    trade_count: int = 0

    def update(self, price: float, quantity: int):
        if quantity <= 0:
            raise ValueError("quantity must be positive")

        self.high = max(self.high, price)
        self.low = min(self.low, price)
        self.close = price
        self.volume += quantity
        self.dollar_volume += price * quantity
        self.trade_count += 1

    @property
    def vwap(self):
        if self.volume == 0:
            return None
        return self.dollar_volume / self.volume

    @classmethod
    def from_first_trade(cls, symbol: str, timestamp: int, price: float, quantity: int, interval: int):
        start = timestamp - timestamp % interval
        end = start + interval

        return cls(
            symbol=symbol,
            start_time=start,
            end_time=end,
            open=price,
            high=price,
            low=price,
            close=price,
            volume=quantity,
            dollar_volume=price * quantity,
            trade_count=1,
        )
```

Must talk about:

```text id="1lsjhp"
open is first trade price
high/low update on every trade
close is latest trade price
VWAP uses price * quantity
bar_start = timestamp - timestamp % interval
```

---

## 5.5 Fill

Represents a fill for a single order.

```python id="hgzfx1"
from dataclasses import dataclass

@dataclass(frozen=True, slots=True)
class Fill:
    order_id: str
    symbol: str
    side: Side
    price: float
    quantity: int
    timestamp: int
    fee: float = 0.0

    @property
    def notional(self):
        return self.price * self.quantity
```

Difference between Trade and Fill:

```text id="cgd6bu"
Trade is market-level execution between buyer and seller.
Fill is order-level execution report for one participant/order.
```

---

## 5.6 Execution Report

```python id="cns0s4"
from dataclasses import dataclass
from enum import Enum

class ExecType(Enum):
    NEW = "NEW"
    TRADE = "TRADE"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    REPLACED = "REPLACED"

@dataclass(frozen=True, slots=True)
class ExecutionReport:
    report_id: str
    order_id: str
    seq_num: int
    status: OrderStatus
    exec_type: ExecType
    timestamp: int
    last_qty: int = 0
    last_price: float | None = None
```

Must talk about:

```text id="x4y9r1"
seq_num is useful for duplicate/missing/out-of-order detection
status represents current order state
exec_type represents what happened in this report
```

---

## 5.7 Position

Tracks quantity and PnL for one symbol.

```python id="mpxaug"
from dataclasses import dataclass

@dataclass
class Position:
    symbol: str
    quantity: int = 0
    avg_price: float = 0.0
    realized_pnl: float = 0.0

    def update_with_fill(self, side: Side, price: float, qty: int):
        signed_qty = qty if side == Side.BUY else -qty

        if self.quantity == 0:
            self.quantity = signed_qty
            self.avg_price = price
            return

        # Same direction: update weighted average price
        if self.quantity * signed_qty > 0:
            total_qty = abs(self.quantity) + abs(signed_qty)
            self.avg_price = (
                self.avg_price * abs(self.quantity) + price * abs(signed_qty)
            ) / total_qty
            self.quantity += signed_qty
            return

        # Opposite direction: closing or flipping
        closing_qty = min(abs(self.quantity), abs(signed_qty))

        if self.quantity > 0:
            self.realized_pnl += (price - self.avg_price) * closing_qty
        else:
            self.realized_pnl += (self.avg_price - price) * closing_qty

        new_qty = self.quantity + signed_qty

        if new_qty == 0:
            self.quantity = 0
            self.avg_price = 0.0
        elif self.quantity * new_qty > 0:
            # Partially reduced but same direction remains
            self.quantity = new_qty
        else:
            # Flipped direction
            self.quantity = new_qty
            self.avg_price = price

    def unrealized_pnl(self, mark_price: float):
        if self.quantity > 0:
            return (mark_price - self.avg_price) * self.quantity
        if self.quantity < 0:
            return (self.avg_price - mark_price) * abs(self.quantity)
        return 0.0
```

Must talk about:

```text id="furnt0"
long position quantity > 0
short position quantity < 0
same-direction fill changes weighted average price
opposite-direction fill realizes PnL
long-to-short or short-to-long crossing is tricky
```

---

## 5.8 Portfolio

Owns many positions.

```python id="vftl72"
from collections import defaultdict

class Portfolio:
    def __init__(self):
        self.positions = {}

    def get_position(self, symbol: str) -> Position:
        if symbol not in self.positions:
            self.positions[symbol] = Position(symbol)
        return self.positions[symbol]

    def apply_fill(self, fill: Fill):
        position = self.get_position(fill.symbol)
        position.update_with_fill(fill.side, fill.price, fill.quantity)

    def total_realized_pnl(self):
        return sum(pos.realized_pnl for pos in self.positions.values())

    def total_unrealized_pnl(self, marks: dict[str, float]):
        total = 0.0
        for symbol, pos in self.positions.items():
            if symbol in marks:
                total += pos.unrealized_pnl(marks[symbol])
        return total
```

Must talk about:

```text id="4m6852"
Portfolio owns positions.
Position owns per-symbol PnL logic.
Do not mix all PnL logic into the backtest engine.
```

---

# 6. Market Data Event Types

## Base Event

```python id="fwny7z"
from dataclasses import dataclass
from enum import Enum

class EventType(Enum):
    QUOTE = "QUOTE"
    TRADE = "TRADE"
    ORDER = "ORDER"
    TIMER = "TIMER"
    SIGNAL = "SIGNAL"

@dataclass(frozen=True, slots=True)
class Event:
    timestamp: int
    event_type: EventType
```

---

## Specific Event Classes

```python id="cn9sri"
@dataclass(frozen=True, slots=True)
class QuoteEvent(Event):
    quote: Quote

@dataclass(frozen=True, slots=True)
class TradeEvent(Event):
    trade: Trade

@dataclass(frozen=True, slots=True)
class TimerEvent(Event):
    name: str
```

Interview note:

```text id="rlwd28"
In Python interviews, I may avoid complex inheritance unless it clearly improves readability. Simple dataclasses with an event_type field are often enough.
```

Simpler version:

```python id="25jc8s"
@dataclass(frozen=True, slots=True)
class MarketEvent:
    timestamp: int
    event_type: EventType
    symbol: str
    payload: dict
```

Tradeoff:

```text id="jlfbnf"
Typed classes are safer and clearer.
Generic payload is more flexible but less type-safe.
```

---

# 7. High-Level System Classes

## 7.1 OrderBook

Owns active orders for one symbol.

```python id="vsgrny"
import heapq

class OrderBook:
    def __init__(self, symbol: str):
        self.symbol = symbol
        self.orders = {}      # order_id -> Order
        self.bids = []        # (-price, timestamp, order_id)
        self.asks = []        # (price, timestamp, order_id)

    def add_order(self, order: Order):
        if order.symbol != self.symbol:
            raise ValueError("wrong symbol")
        if order.order_id in self.orders:
            raise ValueError("duplicate order id")

        self.orders[order.order_id] = order

        if order.side == Side.BUY:
            heapq.heappush(self.bids, (-order.price, order.timestamp, order.order_id))
        else:
            heapq.heappush(self.asks, (order.price, order.timestamp, order.order_id))

    def cancel_order(self, order_id: str):
        if order_id not in self.orders:
            return False
        del self.orders[order_id]
        return True

    def best_bid(self):
        self._clean_bids()
        if not self.bids:
            return None
        _, _, order_id = self.bids[0]
        return self.orders[order_id]

    def best_ask(self):
        self._clean_asks()
        if not self.asks:
            return None
        _, _, order_id = self.asks[0]
        return self.orders[order_id]

    def _clean_bids(self):
        while self.bids:
            neg_price, timestamp, order_id = self.bids[0]
            order = self.orders.get(order_id)
            if order is None or order.price != -neg_price or order.is_filled:
                heapq.heappop(self.bids)
            else:
                break

    def _clean_asks(self):
        while self.asks:
            price, timestamp, order_id = self.asks[0]
            order = self.orders.get(order_id)
            if order is None or order.price != price or order.is_filled:
                heapq.heappop(self.asks)
            else:
                break
```

Must talk about:

```text id="0ucrmg"
orders dict is source of truth
heaps are indexes
lazy deletion handles cancel/modify
best_bid cleans stale bid heap
best_ask cleans stale ask heap
```

---

## 7.2 MatchingEngine

Consumes orders and produces trades/fills.

```python id="gpd4bc"
class MatchingEngine:
    def __init__(self):
        self.books = {}  # symbol -> OrderBook

    def get_book(self, symbol: str) -> OrderBook:
        if symbol not in self.books:
            self.books[symbol] = OrderBook(symbol)
        return self.books[symbol]

    def submit_order(self, order: Order):
        book = self.get_book(order.symbol)
        trades = []

        # Simplified interview version:
        # 1. Match against opposite side while prices cross.
        # 2. Generate trades.
        # 3. If remaining quantity > 0, rest limit order on book.

        return trades
```

Must talk about:

```text id="d7kq4k"
matching logic should be separate from OrderBook storage
OrderBook stores state
MatchingEngine applies execution rules
```

---

## 7.3 MarketDataProcessor

Validates and routes market data.

```python id="r28su2"
class MarketDataProcessor:
    def __init__(self):
        self.latest_quotes = {}
        self.trade_handlers = []

    def on_quote(self, quote: Quote):
        self.latest_quotes[quote.symbol] = quote

    def on_trade(self, trade: Trade):
        for handler in self.trade_handlers:
            handler.on_trade(trade)

    def get_latest_quote(self, symbol: str):
        return self.latest_quotes.get(symbol)
```

Must talk about:

```text id="nomffy"
processor receives events
state classes store data
handlers/strategies consume events
```

---

## 7.4 RiskEngine

Validates orders before acceptance.

```python id="n6w5be"
from dataclasses import dataclass

@dataclass(frozen=True)
class RiskLimit:
    max_order_qty: int
    max_order_notional: float
    max_position: int

class RiskEngine:
    def __init__(self, limits: dict[str, RiskLimit], portfolio: Portfolio):
        self.limits = limits
        self.portfolio = portfolio

    def validate_order(self, order: Order):
        limit = self.limits.get(order.symbol)
        if limit is None:
            return True, "OK"

        if order.quantity > limit.max_order_qty:
            return False, "order quantity too large"

        if order.price is not None and order.price * order.quantity > limit.max_order_notional:
            return False, "order notional too large"

        current_pos = self.portfolio.get_position(order.symbol).quantity
        signed_qty = order.quantity if order.side == Side.BUY else -order.quantity
        projected_pos = current_pos + signed_qty

        if abs(projected_pos) > limit.max_position:
            return False, "position limit breached"

        return True, "OK"
```

Must talk about:

```text id="65bscd"
risk checks should simulate projected state before updating actual state
validation returns reason for rejection
risk engine should not mutate portfolio unless order is accepted
```

---

## 7.5 BacktestEngine

Orchestrates market data, strategy, execution, and portfolio.

```python id="a5z9dn"
class BacktestEngine:
    def __init__(self, strategy, execution_model, portfolio):
        self.strategy = strategy
        self.execution_model = execution_model
        self.portfolio = portfolio

    def run(self, events):
        for event in events:
            signals = self.strategy.on_event(event)
            for signal in signals:
                orders = self.strategy.generate_orders(signal)
                for order in orders:
                    fills = self.execution_model.execute(order, event)
                    for fill in fills:
                        self.portfolio.apply_fill(fill)
```

Must talk about:

```text id="tmrlhw"
BacktestEngine orchestrates.
Strategy decides.
ExecutionModel simulates fills.
Portfolio tracks PnL.
Avoid lookahead bias.
```

---

## 7.6 FeatureCalculator

Maintains rolling features.

```python id="a53lyv"
from collections import defaultdict, deque

class RollingVWAP:
    def __init__(self, window_seconds: int):
        self.window_seconds = window_seconds
        self.trades = deque()
        self.sum_px_qty = 0.0
        self.sum_qty = 0

    def add_trade(self, trade: Trade):
        self.trades.append(trade)
        self.sum_px_qty += trade.price * trade.quantity
        self.sum_qty += trade.quantity
        self._expire(trade.timestamp)

    def _expire(self, now: int):
        cutoff = now - self.window_seconds
        while self.trades and self.trades[0].timestamp < cutoff:
            old = self.trades.popleft()
            self.sum_px_qty -= old.price * old.quantity
            self.sum_qty -= old.quantity

    def value(self):
        if self.sum_qty == 0:
            return None
        return self.sum_px_qty / self.sum_qty


class FeatureCalculator:
    def __init__(self, window_seconds: int):
        self.vwap_by_symbol = defaultdict(lambda: RollingVWAP(window_seconds))

    def on_trade(self, trade: Trade):
        self.vwap_by_symbol[trade.symbol].add_trade(trade)

    def get_vwap(self, symbol: str):
        return self.vwap_by_symbol[symbol].value()
```

Must talk about:

```text id="4se88c"
Feature state should be per-symbol.
Rolling windows use deque and running aggregates.
Each trade is inserted once and removed once.
```

---

# 8. Class Method vs Static Method vs Instance Method

This is important for Python LLD interviews.

---

## Instance Method

Uses `self`.

Use when method needs object state.

```python id="v34vdi"
class Position:
    def update_with_fill(self, fill):
        ...
```

Must know:

```text id="y3y89u"
Most business logic methods are instance methods because they mutate or read object state.
```

Examples:

```text id="dp4614"
order.apply_fill(...)
position.update_with_fill(...)
portfolio.apply_fill(...)
order_book.add_order(...)
risk_engine.validate_order(...)
```

---

## Class Method

Uses `cls`.

Use for alternative constructors or class-level factory logic.

```python id="sb733y"
from dataclasses import dataclass

@dataclass
class Order:
    order_id: str
    symbol: str
    side: Side
    price: float
    quantity: int
    timestamp: int

    @classmethod
    def from_message(cls, msg: dict):
        return cls(
            order_id=msg["order_id"],
            symbol=msg["symbol"],
            side=Side(msg["side"]),
            price=float(msg["price"]),
            quantity=int(msg["quantity"]),
            timestamp=int(msg["timestamp"]),
        )
```

Use cases:

```text id="ez2nkq"
from_dict
from_csv_row
from_json
from_message
from_first_trade
empty
default_config
```

Interview phrase:

```text id="9m7izg"
I’ll use a classmethod as an alternative constructor when building a domain object from raw external data.
```

---

## Static Method

Does not use `self` or `cls`.

Use for pure helper logic that belongs conceptually to the class.

```python id="cogw2n"
class PriceUtils:
    @staticmethod
    def mid_price(bid: float, ask: float):
        return (bid + ask) / 2.0

    @staticmethod
    def spread(bid: float, ask: float):
        return ask - bid
```

Or inside a domain class:

```python id="gc78li"
class BarBuilder:
    @staticmethod
    def bucket_start(timestamp: int, interval: int):
        return timestamp - timestamp % interval
```

Use staticmethod for:

```text id="t4f1mb"
pure calculations
timestamp bucket calculation
price rounding
symbol normalization
input validation helpers
```

Interview phrase:

```text id="9qfbvs"
I’ll use a staticmethod for pure utility logic that does not depend on instance state.
```

---

## Property

Use `@property` for computed attributes.

```python id="zf1xjs"
@dataclass
class Quote:
    bid: float
    ask: float

    @property
    def mid(self):
        return (self.bid + self.ask) / 2

    @property
    def spread(self):
        return self.ask - self.bid
```

Good for:

```text id="7q5xnp"
quote.mid
quote.spread
order.is_filled
position.market_value
status.is_terminal
```

Avoid expensive properties if not obvious.

Interview phrase:

```text id="2tlqbi"
I’ll use property for cheap derived values that behave like attributes.
```

---

# 9. Important Special Methods

## `__init__`

Constructor.

Usually generated by dataclass.

Manual use:

```python id="75w0yg"
class OrderBook:
    def __init__(self, symbol):
        self.symbol = symbol
        self.orders = {}
        self.bids = []
        self.asks = []
```

---

## `__repr__`

Dataclass gives this automatically.

Useful for debugging.

```python id="nm9eti"
@dataclass
class Trade:
    trade_id: str
    symbol: str
    price: float
    quantity: int
```

Prints readable object.

---

## `__lt__`

Defines less-than comparison.

Use carefully for heap/custom sorting.

```python id="47njr8"
class Task:
    def __lt__(self, other):
        return self.priority < other.priority
```

Interview-safe alternative:

```python id="zkaxha"
heapq.heappush(heap, (priority, sequence_number, task_id))
```

Why?

```text id="6gfw8c"
Tuple keys make priority rules explicit.
```

---

## `__hash__` and `__eq__`

Frozen dataclasses can be hashable.

Useful for keys:

```python id="0ypywi"
@dataclass(frozen=True)
class ContractKey:
    symbol: str
    expiry: str
    strike: float
    option_type: str
```

Then:

```python id="dk8nab"
quotes = {}
quotes[ContractKey("NIFTY", "2026-06-25", 24000, "CALL")] = quote
```

Must talk about:

```text id="aauskm"
Only immutable identity objects should be hashable.
Do not hash mutable objects whose fields can change.
```

---

# 10. Common Domain Enums

## Side

```python id="kd9zd8"
class Side(Enum):
    BUY = "BUY"
    SELL = "SELL"

    def sign(self):
        return 1 if self == Side.BUY else -1

    def opposite(self):
        return Side.SELL if self == Side.BUY else Side.BUY
```

---

## OrderStatus

```python id="95gi4p"
class OrderStatus(Enum):
    NEW = "NEW"
    ACKED = "ACKED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"

    @property
    def is_terminal(self):
        return self in {
            OrderStatus.FILLED,
            OrderStatus.CANCELLED,
            OrderStatus.REJECTED,
        }
```

---

## OrderType

```python id="uvthyu"
class OrderType(Enum):
    LIMIT = "LIMIT"
    MARKET = "MARKET"
```

---

## EventType

```python id="5sk7aq"
class EventType(Enum):
    TRADE = "TRADE"
    QUOTE = "QUOTE"
    ORDER = "ORDER"
    FILL = "FILL"
    TIMER = "TIMER"
```

---

## TimeInForce

```python id="uk6zsv"
class TimeInForce(Enum):
    DAY = "DAY"
    IOC = "IOC"
    FOK = "FOK"
```

---

## OptionType

```python id="sq4m76"
class OptionType(Enum):
    CALL = "CALL"
    PUT = "PUT"
```

---

## ValidationSeverity

```python id="eajsb1"
class ValidationSeverity(Enum):
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"
```

---

# 11. Useful Datatypes by Problem

## Order Book / Matching Engine

Use:

```text id="c2zh3j"
Order
Trade
Fill
OrderBook
PriceLevel
MatchingEngine
Side
OrderType
OrderStatus
TimeInForce
```

Optional:

```python id="airzut"
@dataclass
class PriceLevel:
    price: float
    order_ids: deque
    total_quantity: int = 0
```

Must talk about:

```text id="21x7l4"
PriceLevel groups FIFO orders at same price.
OrderBook owns price levels.
MatchingEngine owns execution logic.
```

---

## Market Data Processor

Use:

```text id="dpujlp"
Quote
Trade
MarketEvent
MarketDataProcessor
SequenceTracker
GapDetector
```

Must talk about:

```text id="r98w1e"
Quote and Trade are immutable records.
Processor stores latest state.
SequenceTracker validates stream order.
```

---

## Bar Aggregator

Use:

```text id="cs5fcv"
Trade
Bar
BarBuilder
BarAggregator
```

Must talk about:

```text id="5xb6t5"
Bar.from_first_trade is a classmethod.
Bar.update is an instance method.
BarBuilder.bucket_start can be a staticmethod.
```

---

## Backtesting Engine

Use:

```text id="b6qgjg"
MarketEvent
Signal
Order
Fill
Strategy
ExecutionModel
Portfolio
BacktestEngine
```

Must talk about:

```text id="tevf13"
Strategy should not mutate portfolio directly.
ExecutionModel converts orders to fills.
Portfolio applies fills.
BacktestEngine orchestrates.
```

---

## Risk Engine

Use:

```text id="o7hlzo"
Order
RiskLimit
RiskDecision
RiskEngine
Portfolio
Position
```

Example:

```python id="iw1vbl"
@dataclass(frozen=True)
class RiskDecision:
    accepted: bool
    reason: str
```

Must talk about:

```text id="8uwpom"
RiskEngine should return decision and reason.
It should validate projected state before mutation.
```

---

## Reconciliation Engine

Use:

```text id="c48hr1"
Trade
ReconciliationResult
Mismatch
TradeMatcher
ReconciliationEngine
```

Example:

```python id="9cvtbq"
@dataclass(frozen=True)
class Mismatch:
    trade_id: str
    field: str
    left_value: object
    right_value: object
    reason: str
```

Must talk about:

```text id="k12mxi"
Represent mismatches explicitly.
Do not just print errors.
Return structured results.
```

---

## Data Quality Validator

Use:

```text id="er2kwf"
ValidationRule
ValidationError
ValidationResult
DataQualityChecker
ValidationSeverity
```

Example:

```python id="761mld"
@dataclass(frozen=True)
class ValidationError:
    rule_name: str
    severity: ValidationSeverity
    message: str
    symbol: str | None = None
    timestamp: int | None = None
```

Must talk about:

```text id="k5o6g5"
Rules should be pluggable.
Validation result should collect errors.
Severity helps decide fail/warn behavior.
```

---

## Feature Store / Feature Calculator

Use:

```text id="s86zfz"
FeatureDefinition
FeatureValue
FeatureCalculator
RollingWindow
FeatureStore
```

Example:

```python id="28nwyg"
@dataclass(frozen=True)
class FeatureKey:
    symbol: str
    feature_name: str
    timestamp: int
    window_seconds: int
```

Must talk about:

```text id="fvy48s"
FeatureKey should be immutable and hashable for cache lookup.
```

---

# 12. Good Class Responsibility Design

## Bad Design

```text id="a3bccp"
One class does:
- parse events
- store orders
- match trades
- calculate PnL
- check risk
- write files
```

This is too much.

---

## Good Design

```text id="ogmwuk"
Parser              -> raw input to typed objects
OrderBook           -> stores active orders
MatchingEngine      -> matches orders
RiskEngine          -> validates orders
Portfolio           -> tracks positions/PnL
BacktestEngine      -> orchestrates simulation
DataQualityChecker  -> validates data
```

Interview phrase:

```text id="yn87rm"
I’ll separate state ownership from orchestration so each class has a clear responsibility and is easier to test.
```

---

# 13. Factory Methods and Parsing

In interview problems, inputs often come as strings or dictionaries.

Use classmethods for parsing.

## From Dictionary

```python id="2q5d18"
@dataclass
class Trade:
    trade_id: str
    symbol: str
    price: float
    quantity: int
    timestamp: int

    @classmethod
    def from_dict(cls, row: dict):
        return cls(
            trade_id=row["trade_id"],
            symbol=row["symbol"],
            price=float(row["price"]),
            quantity=int(row["quantity"]),
            timestamp=int(row["timestamp"]),
        )
```

---

## From String

```python id="7sufk0"
@dataclass
class OrderMessage:
    command: str
    order_id: str
    symbol: str
    side: Side
    price: float
    quantity: int

    @classmethod
    def parse(cls, line: str):
        parts = line.split()
        return cls(
            command=parts[0],
            order_id=parts[1],
            symbol=parts[2],
            side=Side(parts[3]),
            price=float(parts[4]),
            quantity=int(parts[5]),
        )
```

Must talk about:

```text id="n1nxtj"
Parsing should be separate from business logic.
Invalid raw messages should fail early with clear error.
```

---

# 14. Validation: Where Should It Live?

## In Dataclass

Use for universal invariants.

```text id="40bn86"
price > 0
quantity > 0
bid <= ask
valid side
```

## In Service Class

Use for contextual rules.

```text id="by8jnj"
risk limit check
duplicate order id
order book symbol match
state transition validity
position limit breach
```

Example:

```text id="nmr8d7"
An order with price > 0 is universally valid.
But whether that order breaches risk depends on current portfolio state.
```

Interview phrase:

```text id="044qib"
I’ll keep object-level validation inside the dataclass and context-dependent validation inside the service that owns the state.
```

---

# 15. Exceptions vs Return Values

## Raise Exceptions For Programmer/Data Errors

Examples:

```text id="09vt8g"
negative price
invalid enum
malformed input
fill quantity greater than remaining quantity
```

## Return Decision Objects For Business Rejections

Examples:

```text id="5md93x"
risk rejected
order not found
duplicate cancel
insufficient liquidity
```

Example:

```python id="u55134"
@dataclass(frozen=True)
class Result:
    success: bool
    message: str
```

Interview phrase:

```text id="baez5k"
For malformed data I may raise an exception. For expected business outcomes like risk rejection, I prefer returning a structured decision.
```

---

# 16. Important Method Naming

Use clear verbs:

```text id="fmkfr6"
add_order
cancel_order
modify_order
submit_order
match_order
apply_fill
update_with_trade
update_with_quote
validate_order
get_latest_quote
get_position
get_vwap
get_best_bid
get_best_ask
process_event
reconcile
```

Avoid vague names:

```text id="ppfv23"
do
process
handle
run_logic
update_everything
```

Better:

```text id="dxxgzz"
process_event is okay for orchestration.
apply_fill is better than update for portfolio.
validate_order is better than check.
```

---

# 17. Common Interfaces

## Strategy Interface

```python id="ouwrp9"
class Strategy:
    def on_event(self, event):
        raise NotImplementedError

    def generate_orders(self, signal):
        raise NotImplementedError
```

Interview phrase:

```text id="2qtwuh"
In a simple interview implementation I may use a base class with NotImplementedError instead of advanced abstract base classes.
```

---

## Execution Model Interface

```python id="v4jqip"
class ExecutionModel:
    def execute(self, order: Order, market_event):
        raise NotImplementedError
```

Examples:

```text id="r3ja20"
ImmediateFillExecutionModel
SlippageExecutionModel
LimitOrderExecutionModel
```

---

## Validation Rule Interface

```python id="nj7o3v"
class ValidationRule:
    def validate(self, row):
        raise NotImplementedError
```

Concrete rule:

```python id="zo8w29"
class PositivePriceRule:
    def validate(self, row):
        if row["price"] <= 0:
            return ValidationError(
                rule_name="PositivePriceRule",
                severity=ValidationSeverity.ERROR,
                message="price must be positive",
                symbol=row.get("symbol"),
                timestamp=row.get("timestamp"),
            )
        return None
```

---

# 18. Using Protocols for Interfaces

In advanced Python, `Protocol` is useful for structural typing.

```python id="6hm2fs"
from typing import Protocol

class EventHandler(Protocol):
    def on_trade(self, trade: Trade) -> None:
        ...
```

But in interviews:

```text id="7d0vc0"
Use Protocol only if the interviewer seems interested in typing/design depth.
Otherwise, simple classes are enough.
```

---

# 19. Type Hints You Should Use

Basic examples:

```python id="hkvk5d"
orders: dict[str, Order]
trades: list[Trade]
positions: dict[str, Position]
latest_quotes: dict[str, Quote]
```

Optional:

```python id="sqpbx8"
def get_latest_quote(self, symbol: str) -> Quote | None:
    ...
```

Tuple:

```python id="l6576z"
def best_bid(self) -> tuple[float, int] | None:
    ...
```

List return:

```python id="6f6xca"
def match_order(self, order: Order) -> list[Trade]:
    ...
```

Interview phrase:

```text id="t17kwm"
I’ll add type hints for readability, but I’ll keep the implementation simple.
```

---

# 20. Immutability vs Mutability

## Immutable Objects

Good for records that should not change after creation:

```text id="1wgfre"
Trade
Fill
Quote
ExecutionReport
OptionContract
FeatureKey
ValidationError
```

Use:

```python id="ew6s61"
@dataclass(frozen=True)
class Fill:
    ...
```

## Mutable Objects

Good for stateful entities:

```text id="a8t3kf"
Order remaining quantity
Position quantity/PnL
Bar current high/low/close
RollingWindow contents
OrderBook active orders
Portfolio positions
```

Interview phrase:

```text id="e1mzgi"
I’ll keep immutable records immutable, but stateful objects like Position or OrderBook need to mutate as events arrive.
```

---

# 21. Composition Over Inheritance

Prefer composition.

Bad:

```text id="5disno"
class BacktestEngine inherits from Strategy and Portfolio and ExecutionModel
```

Good:

```python id="uycj2j"
class BacktestEngine:
    def __init__(self, strategy, execution_model, portfolio):
        self.strategy = strategy
        self.execution_model = execution_model
        self.portfolio = portfolio
```

Interview phrase:

```text id="qugnvp"
I’ll use composition because the engine has a strategy, execution model, and portfolio; it is not any one of them.
```

---

# 22. Class Design by Real IMC-Style Problem

## Problem: Market Data Analytics Engine

Datatypes:

```text id="lo5d4u"
Quote
Trade
SymbolState
MarketDataAnalyticsEngine
```

Design:

```python id="6glkdk"
from dataclasses import dataclass
from collections import defaultdict, deque

@dataclass(frozen=True)
class Quote:
    symbol: str
    bid: float
    ask: float
    timestamp: int

    @property
    def mid(self):
        return (self.bid + self.ask) / 2

    @property
    def spread(self):
        return self.ask - self.bid


@dataclass(frozen=True)
class Trade:
    symbol: str
    price: float
    quantity: int
    timestamp: int


class SymbolState:
    def __init__(self):
        self.latest_quote = None
        self.trades = deque()
        self.sum_px_qty = 0.0
        self.sum_qty = 0


class MarketDataAnalyticsEngine:
    def __init__(self, window_seconds):
        self.window_seconds = window_seconds
        self.state = defaultdict(SymbolState)

    def update_quote(self, quote: Quote):
        self.state[quote.symbol].latest_quote = quote

    def update_trade(self, trade: Trade):
        st = self.state[trade.symbol]
        st.trades.append(trade)
        st.sum_px_qty += trade.price * trade.quantity
        st.sum_qty += trade.quantity

        cutoff = trade.timestamp - self.window_seconds
        while st.trades and st.trades[0].timestamp < cutoff:
            old = st.trades.popleft()
            st.sum_px_qty -= old.price * old.quantity
            st.sum_qty -= old.quantity

    def get_mid(self, symbol):
        quote = self.state[symbol].latest_quote
        return None if quote is None else quote.mid

    def get_vwap(self, symbol):
        st = self.state[symbol]
        if st.sum_qty == 0:
            return None
        return st.sum_px_qty / st.sum_qty
```

Must talk about:

```text id="udivlr"
SymbolState groups per-symbol mutable state.
Quote and Trade are immutable input records.
Engine exposes clear update/query APIs.
```

---

# 23. Problem: Order State Machine

Datatypes:

```text id="o4sdtk"
OrderStatus
ExecutionReport
StateTransitionValidator
```

Code:

```python id="d0jt5h"
class StateTransitionValidator:
    VALID = {
        OrderStatus.NEW: {OrderStatus.ACKED, OrderStatus.REJECTED},
        OrderStatus.ACKED: {
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.FILLED,
            OrderStatus.CANCELLED,
        },
        OrderStatus.PARTIALLY_FILLED: {
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.FILLED,
            OrderStatus.CANCELLED,
        },
        OrderStatus.FILLED: set(),
        OrderStatus.CANCELLED: set(),
        OrderStatus.REJECTED: set(),
    }

    @classmethod
    def is_valid_transition(cls, old_status, new_status):
        return new_status in cls.VALID.get(old_status, set())
```

Why classmethod?

```text id="v4wij5"
It uses class-level transition table and does not require instance state.
```

Could also be staticmethod.

Better as classmethod if subclasses/custom transition tables may exist.

---

# 24. Problem: Bar Builder

Datatypes:

```text id="ydjstx"
Trade
Bar
BarAggregator
```

Important methods:

```text id="y7l1ip"
Bar.from_first_trade      -> classmethod
Bar.update                -> instance method
BarAggregator.on_trade    -> instance method
bucket_start              -> staticmethod
```

Code:

```python id="madkpl"
class BarAggregator:
    def __init__(self, interval):
        self.interval = interval
        self.current = {}

    @staticmethod
    def bucket_start(timestamp, interval):
        return timestamp - timestamp % interval

    def on_trade(self, trade: Trade):
        start = self.bucket_start(trade.timestamp, self.interval)
        key = (trade.symbol, start)

        if key not in self.current:
            self.current[key] = Bar.from_first_trade(
                trade.symbol,
                trade.timestamp,
                trade.price,
                trade.quantity,
                self.interval,
            )
        else:
            self.current[key].update(trade.price, trade.quantity)
```

Must talk about:

```text id="1jp1iw"
classmethod constructs bar from first trade
staticmethod computes bucket without needing object state
instance method updates aggregator state
```

---

# 25. Problem: Reconciliation Engine

Datatypes:

```text id="80uqzq"
Trade
Mismatch
ReconciliationResult
ReconciliationEngine
```

Code:

```python id="ff3d8o"
from dataclasses import dataclass, field

@dataclass
class ReconciliationResult:
    missing_left: list[str] = field(default_factory=list)
    missing_right: list[str] = field(default_factory=list)
    mismatches: list[Mismatch] = field(default_factory=list)

    @property
    def is_clean(self):
        return (
            not self.missing_left
            and not self.missing_right
            and not self.mismatches
        )


class ReconciliationEngine:
    def reconcile(self, left_trades: list[Trade], right_trades: list[Trade]):
        left = {t.trade_id: t for t in left_trades}
        right = {t.trade_id: t for t in right_trades}

        result = ReconciliationResult()

        for trade_id in left:
            if trade_id not in right:
                result.missing_right.append(trade_id)

        for trade_id in right:
            if trade_id not in left:
                result.missing_left.append(trade_id)

        for trade_id in left.keys() & right.keys():
            l = left[trade_id]
            r = right[trade_id]

            if l.price != r.price:
                result.mismatches.append(
                    Mismatch(trade_id, "price", l.price, r.price, "price mismatch")
                )

        return result
```

Must talk about:

```text id="xcuflt"
Return structured result, not just print.
Separate exact matching from fuzzy matching.
```

---

# 26. Problem: Feature Store

Datatypes:

```text id="w2er5c"
FeatureKey
FeatureValue
FeatureStore
FeatureCalculator
```

Code:

```python id="68mtyx"
@dataclass(frozen=True)
class FeatureKey:
    symbol: str
    feature_name: str
    timestamp: int
    window_seconds: int


@dataclass(frozen=True)
class FeatureValue:
    key: FeatureKey
    value: float


class FeatureStore:
    def __init__(self):
        self.cache = {}

    def get(self, key: FeatureKey):
        return self.cache.get(key)

    def put(self, value: FeatureValue):
        self.cache[value.key] = value
```

Must talk about:

```text id="1ddwzp"
FeatureKey is immutable and hashable.
FeatureStore caches computed features.
FeatureCalculator owns computation.
```

---

# 27. Problem: Data Quality Checker

Datatypes:

```text id="eup31a"
ValidationRule
ValidationError
ValidationResult
DataQualityChecker
```

Code:

```python id="324eh9"
@dataclass
class ValidationResult:
    errors: list[ValidationError] = field(default_factory=list)

    def add_error(self, error: ValidationError):
        self.errors.append(error)

    @property
    def is_valid(self):
        return len(self.errors) == 0


class DataQualityChecker:
    def __init__(self, rules):
        self.rules = rules

    def validate_row(self, row):
        result = ValidationResult()
        for rule in self.rules:
            error = rule.validate(row)
            if error is not None:
                result.add_error(error)
        return result
```

Must talk about:

```text id="i20qgq"
Rules are pluggable.
ValidationResult collects all errors.
Useful for batch research datasets.
```

---

# 28. Cheat Sheet: Which Method Type to Use?

| Situation                              | Use              |
| -------------------------------------- | ---------------- |
| Mutates object state                   | instance method  |
| Reads object state                     | instance method  |
| Alternative constructor                | classmethod      |
| Parses raw dict/string into object     | classmethod      |
| Uses class-level configuration/table   | classmethod      |
| Pure helper calculation                | staticmethod     |
| Cheap derived value                    | property         |
| Object validation after dataclass init | `__post_init__`  |
| Immutable key object                   | frozen dataclass |
| Many small objects                     | slots dataclass  |

Examples:

```text id="ethl2t"
Order.apply_fill                  -> instance method
Position.update_with_fill         -> instance method
Bar.update                        -> instance method
Bar.from_first_trade              -> classmethod
Order.from_message                -> classmethod
StateTransitionValidator.is_valid -> classmethod
BarBuilder.bucket_start           -> staticmethod
Quote.mid                         -> property
Order.is_filled                   -> property
```

---

# 29. What to Say in Interview

## On Dataclasses

```text id="oflpqg"
I’ll use dataclasses for domain records like Order, Trade, Quote, and Fill because they mostly store structured data and dataclasses reduce boilerplate.
```

## On Enums

```text id="9aoazj"
I’ll use enums for fields with fixed values, such as side, order type, and order status, to avoid string typo bugs and make transitions explicit.
```

## On Frozen Dataclasses

```text id="ppc6fm"
For immutable identifiers like OptionContract or FeatureKey, I’ll use frozen dataclasses so they can safely be used as dictionary keys.
```

## On Class Methods

```text id="jc38fu"
I’ll use classmethods as alternative constructors, for example to build an Order from a raw message or a Bar from its first trade.
```

## On Static Methods

```text id="f47quv"
I’ll use staticmethods for pure helper logic like timestamp bucket calculation or price normalization, where no instance state is needed.
```

## On Properties

```text id="mmd5yv"
I’ll use properties for cheap derived values like quote.mid, quote.spread, and order.is_filled.
```

## On Class Responsibility

```text id="91pt8a"
I’ll keep data records separate from stateful managers. For example, Order is data, OrderBook stores active orders, and MatchingEngine applies matching logic.
```

---

# 30. Common Mistakes to Avoid

## Mistake 1: Mutable Default Arguments

Bad:

```python id="1z091g"
@dataclass
class Book:
    orders: dict = {}
```

Good:

```python id="y66d15"
@dataclass
class Book:
    orders: dict = field(default_factory=dict)
```

---

## Mistake 2: Too Much Inheritance

Avoid deep hierarchy unless needed.

Prefer:

```text id="m9ao9q"
composition
simple classes
clear ownership
```

---

## Mistake 3: Stringly-Typed Statuses

Bad:

```python id="f49hxd"
if status == "FILLED":
    ...
```

Better:

```python id="ygspn8"
if status == OrderStatus.FILLED:
    ...
```

---

## Mistake 4: Mixing Parsing and Business Logic

Bad:

```text id="licuw2"
OrderBook.add_order parses string input and modifies book and checks risk.
```

Better:

```text id="ss6eb6"
Parser creates Order.
RiskEngine validates Order.
OrderBook stores Order.
MatchingEngine matches Order.
```

---

## Mistake 5: Using Staticmethod for Stateful Logic

Bad:

```python id="al6tl4"
class Portfolio:
    @staticmethod
    def apply_fill(fill):
        ...
```

Good:

```python id="0kdxrz"
class Portfolio:
    def apply_fill(self, fill):
        ...
```

Because portfolio state changes.

---

## Mistake 6: Overengineering Too Early

Do not start with:

```text id="dkaq75"
abstract factories
complex inheritance
metaclasses
plugin frameworks
thread pools
```

Start simple:

```text id="vschy1"
dataclasses
enums
dict/deque/heap
clear methods
simple service classes
```

---

# 31. Minimal Template for Any IMC LLD Problem

Use this skeleton mentally.

```python id="nw9plv"
from dataclasses import dataclass, field
from enum import Enum
from collections import defaultdict, deque
import heapq


class SomeEnum(Enum):
    A = "A"
    B = "B"


@dataclass(frozen=True)
class InputEvent:
    id: str
    timestamp: int


@dataclass
class MutableState:
    value: int = 0


@dataclass(frozen=True)
class Result:
    success: bool
    message: str


class StateStore:
    def __init__(self):
        self.by_id = {}

    def add(self, item):
        ...

    def get(self, item_id):
        return self.by_id.get(item_id)


class Processor:
    def __init__(self, store: StateStore):
        self.store = store

    def process(self, event: InputEvent) -> Result:
        ...
```

Interview explanation:

```text id="3jnfgk"
I’ll model immutable inputs as dataclasses, mutable system state in state classes, and orchestration/business logic in processor/service classes.
```

---

# 32. Final High-Level Class Map for IMC Prep

## Market Data

```text id="c5pw4n"
Quote
Trade
MarketEvent
SequenceTracker
MarketDataProcessor
GapDetector
OutlierDetector
BarAggregator
FeatureCalculator
```

## Order Management

```text id="f8zvwu"
Order
Fill
ExecutionReport
OrderBook
PriceLevel
MatchingEngine
OrderStateMachine
```

## Portfolio / Risk

```text id="66794x"
Position
Portfolio
RiskLimit
RiskDecision
RiskEngine
PnLCalculator
```

## Backtesting / Research

```text id="k5d6vt"
Signal
Strategy
ExecutionModel
BacktestEngine
FeatureKey
FeatureValue
FeatureStore
HistoricalReplayEngine
```

## Data Engineering

```text id="77qu3r"
ValidationRule
ValidationError
ValidationResult
DataQualityChecker
PartitionKey
DatasetWriter
ReconciliationEngine
```

---

# 33. Final Mental Model

For IMC Python Developer LLD:

```text id="p6wrlh"
Use dataclasses for structured records.
Use enums for fixed domain values.
Use frozen dataclasses for immutable keys/events.
Use mutable classes for stateful systems.
Use instance methods for state mutation.
Use classmethods for alternative constructors.
Use staticmethods for pure helpers.
Use properties for cheap derived fields.
Separate data, state, and orchestration.
```

The interview-winning design style is:

```text id="h66iyt"
simple
typed
explicit
testable
domain-aware
data-structure-aware
```

Do not overengineer.

Build small correct classes, state your invariants, and explain why each object owns the state it owns.
