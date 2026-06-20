"""
Event-Driven Backtesting Engine (low-level design).

The pipeline mirrors how a real trading system is wired, with each stage emitting
events consumed by the next:

    MarketDataEvent  --(Strategy)-->  Signal
    Signal           --(Portfolio)->  Order
    Order            --(ExecutionSimulator on a *later* bar)-->  Fill
    Fill             --(Portfolio)-->  position / cash / PnL update

Why an event QUEUE (a time-ordered heap) rather than a simple for-loop?
    It is the single most important design choice for correctness. Every event
    carries a timestamp, and the engine always processes the earliest event next.
    Because an Order produced while handling bar N is enqueued *after* bar N's
    market event, it can only be filled against bar N+1 (or later, with latency).
    That structurally prevents LOOKAHEAD BIAS: a strategy can never trade on a
    price it could not have known yet. (See BacktestEngine.run for the ordering.)

Design seams (each a small, swappable class — the follow-ups slot in here):
    - SlippageModel      : how the fill price deviates from the quoted price.
    - CommissionModel    : transaction costs.
    - ExecutionSimulator : limit orders, partial fills, latency, liquidity caps.
    - Strategy           : signal generation (sees only past/current data).
    - Portfolio          : multi-symbol positions, cash, realized/unrealized PnL.

Prices and quantities use float, the convention for backtest analytics (returns,
Sharpe, drawdown). Swap in Decimal if exact cash-ledger accounting is required.
"""

from __future__ import annotations

import heapq
import itertools
import math
from abc import ABC, abstractmethod
from collections import defaultdict, deque
from dataclasses import dataclass, field
from enum import Enum

Symbol = str


# =========================================================================== #
# Enums
# =========================================================================== #
class EventType(Enum):
    MARKET = "MARKET"
    SIGNAL = "SIGNAL"
    ORDER = "ORDER"
    FILL = "FILL"


class Side(Enum):
    BUY = "BUY"
    SELL = "SELL"

    @property
    def sign(self) -> int:
        """+1 for BUY, -1 for SELL — lets position math stay branch-free."""
        return 1 if self is Side.BUY else -1


class OrderType(Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"


class OrderStatus(Enum):
    NEW = "NEW"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"


class SignalType(Enum):
    GO_LONG = "GO_LONG"    # target a long position
    GO_SHORT = "GO_SHORT"  # target a short position
    EXIT = "EXIT"          # flatten to zero


# =========================================================================== #
# Events (the messages flowing through the queue)
# =========================================================================== #
@dataclass(frozen=True, slots=True)
class MarketDataEvent:
    """One bar/tick of market data for a single symbol."""
    timestamp: float
    symbol: Symbol
    price: float
    volume: float = math.inf  # available liquidity; inf = unlimited
    kind: EventType = field(default=EventType.MARKET, init=False)


@dataclass(frozen=True, slots=True)
class Signal:
    """A strategy's intent for a symbol. The strategy decides *direction*; the
    portfolio decides *size* (separation of alpha from risk/sizing)."""
    timestamp: float
    symbol: Symbol
    type: SignalType
    strength: float = 1.0  # 0..1, could scale position size
    kind: EventType = field(default=EventType.SIGNAL, init=False)


@dataclass(slots=True)
class Order:
    """A working order. Mutable because it accumulates fills over time (partial
    fills leave it resting until complete)."""
    order_id: int
    timestamp: float            # creation time (used for latency)
    symbol: Symbol
    side: Side
    order_type: OrderType
    quantity: float
    limit_price: float | None = None
    filled_quantity: float = 0.0
    status: OrderStatus = OrderStatus.NEW
    kind: EventType = field(default=EventType.ORDER, init=False)

    @property
    def remaining(self) -> float:
        return self.quantity - self.filled_quantity


@dataclass(frozen=True, slots=True)
class Fill:
    """An execution: part or all of an order traded at a price, with costs."""
    timestamp: float
    order_id: int
    symbol: Symbol
    side: Side
    quantity: float
    price: float          # execution price (already includes slippage)
    commission: float
    kind: EventType = field(default=EventType.FILL, init=False)


# =========================================================================== #
# Slippage models (follow-up: slippage)
# =========================================================================== #
class SlippageModel(ABC):
    """Maps a reference price to the price actually paid/received. Buying pushes
    the price up, selling pushes it down — you trade against the spread/impact."""

    @abstractmethod
    def apply(self, price: float, side: Side, quantity: float) -> float: ...


class NoSlippage(SlippageModel):
    def apply(self, price: float, side: Side, quantity: float) -> float:
        return price


class FixedSlippage(SlippageModel):
    """A constant adverse amount per share (e.g. half the bid-ask spread)."""

    def __init__(self, amount: float) -> None:
        self._amount = amount

    def apply(self, price: float, side: Side, quantity: float) -> float:
        return price + side.sign * self._amount


class PercentSlippage(SlippageModel):
    """Adverse move proportional to price (a simple market-impact proxy)."""

    def __init__(self, fraction: float) -> None:
        self._fraction = fraction

    def apply(self, price: float, side: Side, quantity: float) -> float:
        return price * (1 + side.sign * self._fraction)


# =========================================================================== #
# Commission models (follow-up: transaction costs)
# =========================================================================== #
class CommissionModel(ABC):
    @abstractmethod
    def calculate(self, quantity: float, price: float) -> float: ...


class NoCommission(CommissionModel):
    def calculate(self, quantity: float, price: float) -> float:
        return 0.0


class PerShareCommission(CommissionModel):
    def __init__(self, per_share: float, minimum: float = 0.0) -> None:
        self._per_share = per_share
        self._minimum = minimum

    def calculate(self, quantity: float, price: float) -> float:
        return max(self._minimum, self._per_share * quantity)


class PercentCommission(CommissionModel):
    def __init__(self, fraction: float) -> None:
        self._fraction = fraction

    def calculate(self, quantity: float, price: float) -> float:
        return self._fraction * quantity * price


# =========================================================================== #
# Execution simulator (follow-ups: limit orders, partial fills, latency)
# =========================================================================== #
class ExecutionSimulator:
    """Turns resting orders into fills against incoming market data.

    Models:
        - latency        : an order cannot fill before created_ts + latency.
        - limit orders   : fill only if the market price crosses the limit.
        - partial fills  : at most `max_participation` of the bar's volume per bar;
                           an unfilled remainder rests for the next bar.
        - slippage/costs : delegated to the injected models.
    """

    def __init__(
        self,
        slippage: SlippageModel | None = None,
        commission: CommissionModel | None = None,
        latency: float = 0.0,
        max_participation: float = 1.0,
    ) -> None:
        self._slippage = slippage or NoSlippage()
        self._commission = commission or NoCommission()
        self._latency = latency
        self._max_participation = max_participation

    def try_fill(self, order: Order, market: MarketDataEvent) -> Fill | None:
        """Attempt to (partially) fill `order` against `market`. Returns a Fill,
        or None if the order cannot trade on this bar. Mutates the order's
        filled_quantity / status."""
        # Latency: the order is not yet "arrived" at the venue.
        if market.timestamp < order.timestamp + self._latency:
            return None

        price = market.price
        # Limit-order price check: a buy needs the market at/below its limit; a
        # sell needs it at/above.
        if order.order_type is OrderType.LIMIT:
            assert order.limit_price is not None
            if order.side is Side.BUY and price > order.limit_price:
                return None
            if order.side is Side.SELL and price < order.limit_price:
                return None

        # Liquidity cap -> partial fills. inf volume means fill the whole order.
        available = market.volume * self._max_participation
        fill_qty = min(order.remaining, available)
        if fill_qty <= 0:
            return None

        fill_price = self._slippage.apply(price, order.side, fill_qty)
        commission = self._commission.calculate(fill_qty, fill_price)

        order.filled_quantity += fill_qty
        order.status = (
            OrderStatus.FILLED if order.remaining <= 1e-9 else OrderStatus.PARTIALLY_FILLED
        )
        return Fill(
            timestamp=market.timestamp,
            order_id=order.order_id,
            symbol=order.symbol,
            side=order.side,
            quantity=fill_qty,
            price=fill_price,
            commission=commission,
        )


# =========================================================================== #
# Position + Portfolio (follow-up: multi-symbol portfolio, PnL)
# =========================================================================== #
@dataclass(slots=True)
class Position:
    """Signed position with average-cost accounting (see position_tracker.py for
    the standalone version of this logic)."""
    quantity: float = 0.0
    avg_price: float = 0.0
    realized_pnl: float = 0.0

    def apply_fill(self, side: Side, quantity: float, price: float) -> None:
        signed = side.sign * quantity
        current = self.quantity

        if current == 0 or (current > 0) == (signed > 0):
            # Opening or adding in the same direction -> blend the cost basis.
            new_qty = current + signed
            self.avg_price = (self.avg_price * abs(current) + price * quantity) / abs(new_qty)
            self.quantity = new_qty
            return

        # Opposite direction -> realize PnL on the closed quantity.
        closing = min(quantity, abs(current))
        direction = 1 if current > 0 else -1
        self.realized_pnl += (price - self.avg_price) * closing * direction

        new_qty = current + signed
        if abs(new_qty) < 1e-9:                       # flat
            self.quantity = 0.0
            self.avg_price = 0.0
        elif (new_qty > 0) == (current > 0):          # partial reduce, basis kept
            self.quantity = new_qty
        else:                                         # crossed zero -> new lot
            self.quantity = new_qty
            self.avg_price = price

    def unrealized_pnl(self, mark: float) -> float:
        return (mark - self.avg_price) * self.quantity


class Portfolio:
    """Holds cash and positions across all symbols, converts signals to orders,
    applies fills, and tracks the equity curve."""

    def __init__(self, starting_cash: float, order_size: float) -> None:
        self._cash = starting_cash
        self._order_size = order_size          # shares per long/short target
        self._positions: dict[Symbol, Position] = defaultdict(Position)
        self._marks: dict[Symbol, float] = {}  # latest price per symbol
        self._order_ids = itertools.count(1)
        self.equity_curve: list[tuple[float, float]] = []
        self.fills: list[Fill] = []

    # -- market + fills -------------------------------------------------- #
    def update_market(self, event: MarketDataEvent) -> None:
        self._marks[event.symbol] = event.price

    def on_fill(self, fill: Fill) -> None:
        self._positions[fill.symbol].apply_fill(fill.side, fill.quantity, fill.price)
        # Cash: pay (qty*price + commission) on a buy, receive (qty*price - comm)
        # on a sell. Commission always reduces cash.
        self._cash -= fill.side.sign * fill.quantity * fill.price
        self._cash -= fill.commission
        self.fills.append(fill)

    # -- signal -> order (sizing / risk lives here, not in the strategy) - #
    def generate_order(self, signal: Signal) -> Order | None:
        target = {
            SignalType.GO_LONG: self._order_size,
            SignalType.GO_SHORT: -self._order_size,
            SignalType.EXIT: 0.0,
        }[signal.type]
        delta = target - self._positions[signal.symbol].quantity
        if abs(delta) < 1e-9:
            return None  # already at target -> no order
        side = Side.BUY if delta > 0 else Side.SELL
        return Order(
            order_id=next(self._order_ids),
            timestamp=signal.timestamp,
            symbol=signal.symbol,
            side=side,
            order_type=OrderType.MARKET,
            quantity=abs(delta),
        )

    # -- valuation ------------------------------------------------------- #
    def equity(self) -> float:
        """Cash plus mark-to-market value of all open positions."""
        market_value = sum(
            pos.quantity * self._marks.get(sym, pos.avg_price)
            for sym, pos in self._positions.items()
        )
        return self._cash + market_value

    def record_equity(self, timestamp: float) -> None:
        self.equity_curve.append((timestamp, self.equity()))

    # -- read-only views ------------------------------------------------- #
    @property
    def cash(self) -> float:
        return self._cash

    def position(self, symbol: Symbol) -> Position:
        return self._positions[symbol]

    def realized_pnl(self) -> float:
        return sum(p.realized_pnl for p in self._positions.values())

    def unrealized_pnl(self) -> float:
        return sum(
            p.unrealized_pnl(self._marks.get(sym, p.avg_price))
            for sym, p in self._positions.items()
        )


# =========================================================================== #
# Strategy (signal generation — must not peek at the future)
# =========================================================================== #
class Strategy(ABC):
    """A strategy only ever receives the *current* market event and keeps its own
    history, so it cannot see future data — lookahead bias is impossible here by
    construction, and reinforced by the engine's event ordering."""

    @abstractmethod
    def on_market_data(self, event: MarketDataEvent) -> list[Signal]: ...


class MovingAverageCrossStrategy(Strategy):
    """Classic SMA crossover: go long when the short average crosses above the
    long average, go short on the reverse cross. Per-symbol state, so it works on
    a multi-symbol feed."""

    def __init__(self, short_window: int, long_window: int) -> None:
        if short_window >= long_window:
            raise ValueError("short_window must be < long_window")
        self._short = short_window
        self._long = long_window
        self._prices: dict[Symbol, deque[float]] = defaultdict(
            lambda: deque(maxlen=long_window)
        )
        self._last_state: dict[Symbol, int] = {}  # -1 short, +1 long

    def on_market_data(self, event: MarketDataEvent) -> list[Signal]:
        prices = self._prices[event.symbol]
        prices.append(event.price)
        if len(prices) < self._long:
            return []  # not enough history yet -> no signal (avoids early noise)

        short_ma = sum(list(prices)[-self._short:]) / self._short
        long_ma = sum(prices) / self._long
        state = 1 if short_ma > long_ma else -1

        # Only act on a *change* of regime, not every bar.
        if self._last_state.get(event.symbol) == state:
            return []
        self._last_state[event.symbol] = state

        signal_type = SignalType.GO_LONG if state == 1 else SignalType.GO_SHORT
        return [Signal(event.timestamp, event.symbol, signal_type)]


# =========================================================================== #
# Backtest engine (the event loop)
# =========================================================================== #
class BacktestEngine:
    def __init__(
        self,
        strategy: Strategy,
        portfolio: Portfolio,
        execution: ExecutionSimulator,
    ) -> None:
        self._strategy = strategy
        self._portfolio = portfolio
        self._execution = execution
        # Time-ordered event queue: (timestamp, seq, event). `seq` breaks ties so
        # heapq never has to compare event objects, and preserves insertion order
        # among same-timestamp events (market before the signals it spawns).
        self._queue: list[tuple[float, int, object]] = []
        self._seq = itertools.count()
        self._pending: list[Order] = []  # working orders awaiting fills

    def _push(self, event: object, timestamp: float) -> None:
        heapq.heappush(self._queue, (timestamp, next(self._seq), event))

    def run(self, market_data: list[MarketDataEvent]) -> Portfolio:
        for event in market_data:           # seed the queue with the data feed
            self._push(event, event.timestamp)

        while self._queue:
            _, _, event = heapq.heappop(self._queue)

            if isinstance(event, MarketDataEvent):
                self._on_market(event)
            elif isinstance(event, Signal):
                order = self._portfolio.generate_order(event)
                if order is not None:
                    self._push(order, order.timestamp)
            elif isinstance(event, Order):
                # Orders rest until a *future* market bar fills them. Adding here
                # (after this bar's MarketDataEvent already processed) is what
                # blocks same-bar fills and thus lookahead bias.
                self._pending.append(event)
            elif isinstance(event, Fill):
                self._portfolio.on_fill(event)

        return self._portfolio

    def _on_market(self, event: MarketDataEvent) -> None:
        # 1) Mark to market first, so equity and any sizing reflect this price.
        self._portfolio.update_market(event)

        # 2) Try to fill resting orders for this symbol against the new bar.
        still_pending: list[Order] = []
        for order in self._pending:
            if order.symbol != event.symbol:
                still_pending.append(order)
                continue
            fill = self._execution.try_fill(order, event)
            if fill is not None:
                self._push(fill, fill.timestamp)  # FILL processed by the portfolio
            if order.remaining > 1e-9:
                still_pending.append(order)        # partial / unfilled -> keep resting
        self._pending = still_pending

        # 3) Let the strategy react and emit signals (enqueued AFTER this bar).
        for signal in self._strategy.on_market_data(event):
            self._push(signal, signal.timestamp)

        # 4) Snapshot equity for the performance curve.
        self._portfolio.record_equity(event.timestamp)


# =========================================================================== #
# Performance statistics (a small extra so the demo is meaningful)
# =========================================================================== #
@dataclass(frozen=True, slots=True)
class PerformanceStats:
    total_return: float
    max_drawdown: float
    sharpe: float


def compute_stats(equity_curve: list[tuple[float, float]]) -> PerformanceStats:
    equity = [e for _, e in equity_curve]
    if len(equity) < 2:
        return PerformanceStats(0.0, 0.0, 0.0)

    total_return = equity[-1] / equity[0] - 1

    peak = equity[0]
    max_dd = 0.0
    for value in equity:
        peak = max(peak, value)
        max_dd = max(max_dd, (peak - value) / peak)

    returns = [equity[i] / equity[i - 1] - 1 for i in range(1, len(equity))]
    mean = sum(returns) / len(returns)
    var = sum((r - mean) ** 2 for r in returns) / len(returns)
    std = math.sqrt(var)
    sharpe = (mean / std * math.sqrt(len(returns))) if std > 0 else 0.0
    return PerformanceStats(total_return, max_dd, sharpe)


# =========================================================================== #
# Demo
# =========================================================================== #
def _synthetic_feed(n: int = 200) -> list[MarketDataEvent]:
    """Two symbols on overlapping sine waves so the crossover trades repeatedly."""
    feed: list[MarketDataEvent] = []
    for t in range(n):
        feed.append(MarketDataEvent(t, "AAPL", 150 + 10 * math.sin(t / 8), volume=1_000))
        feed.append(MarketDataEvent(t, "MSFT", 300 + 20 * math.sin(t / 11 + 1), volume=1_000))
    return feed


if __name__ == "__main__":
    strategy = MovingAverageCrossStrategy(short_window=5, long_window=20)
    portfolio = Portfolio(starting_cash=1_000_000, order_size=100)
    execution = ExecutionSimulator(
        slippage=PercentSlippage(0.0005),       # 5 bps adverse
        commission=PerShareCommission(0.005, minimum=1.0),
        latency=0.0,                            # fill on the next bar
        max_participation=1.0,
    )

    engine = BacktestEngine(strategy, portfolio, execution)
    result = engine.run(_synthetic_feed())

    print("=== backtest result ===")
    print(f"  fills executed   : {len(result.fills)}")
    for sym in ("AAPL", "MSFT"):
        pos = result.position(sym)
        print(f"  {sym}: qty={pos.quantity:+.0f} avg={pos.avg_price:.2f} "
              f"realized={pos.realized_pnl:,.2f}")
    print(f"  cash             : {result.cash:,.2f}")
    print(f"  realized PnL     : {result.realized_pnl():,.2f}")
    print(f"  unrealized PnL   : {result.unrealized_pnl():,.2f}")
    print(f"  final equity     : {result.equity():,.2f}")

    stats = compute_stats(result.equity_curve)
    print("\n=== performance ===")
    print(f"  total return     : {stats.total_return:.4%}")
    print(f"  max drawdown     : {stats.max_drawdown:.4%}")
    print(f"  sharpe (per-bar) : {stats.sharpe:.3f}")
