"""
Position Tracker.

Given trades (symbol, side, quantity, price), maintain per symbol:
    - current signed position (long > 0, short < 0)
    - average cost basis (entry price of the open position)
    - realized PnL (locked in when a position is reduced or closed)

and compute unrealized PnL against a mark price.

Correctness rules (the heart of this problem):
    - Adding in the same direction        -> blend into a weighted-average cost;
                                             no PnL is realized.
    - Reducing / closing (opposite side)  -> realize PnL on the closed quantity at
                                             the average cost; the average cost of
                                             the remainder is unchanged.
    - Crossing zero (long <-> short)      -> realize PnL on the part that closes
                                             the old position, then open a NEW
                                             position with the leftover at the
                                             trade price (fresh cost basis).

Sign conventions let one formula serve both sides:
    - position is signed; BUY adds, SELL subtracts.
    - avg_price is a positive cost basis (the price the open lot was entered at).
    - unrealized = (mark - avg_price) * position   (correct for long and short).

Follow-ups:
    - realized PnL        : Position.realized_pnl, accrued on every reduce/close.
    - unrealized PnL      : unrealized_pnl(symbol, mark).
    - long->short crossing: handled explicitly in _apply.
    - corporate actions   : apply_split, apply_cash_dividend, rename_symbol.

All money/size use Decimal for exact arithmetic.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum


class Side(Enum):
    BUY = "BUY"
    SELL = "SELL"


@dataclass(frozen=True, slots=True)
class Trade:
    symbol: str
    side: Side
    quantity: Decimal
    price: Decimal


@dataclass(slots=True)
class Position:
    quantity: Decimal = Decimal(0)      # signed: long > 0, short < 0
    avg_price: Decimal = Decimal(0)     # cost basis of the open position
    realized_pnl: Decimal = Decimal(0)  # locked-in trading PnL
    dividends: Decimal = Decimal(0)     # cash received (long) / paid (short)


def _sign(x: Decimal) -> int:
    return (x > 0) - (x < 0)


class PositionTracker:
    def __init__(self) -> None:
        self._positions: dict[str, Position] = {}

    # ------------------------------------------------------------------ #
    # Trade processing
    # ------------------------------------------------------------------ #
    def record(self, trade: Trade) -> None:
        if trade.quantity <= 0 or trade.price < 0:
            raise ValueError("quantity must be positive and price non-negative")
        signed = trade.quantity if trade.side is Side.BUY else -trade.quantity
        self._apply(trade.symbol, signed, trade.price)

    def _apply(self, symbol: str, signed_qty: Decimal, price: Decimal) -> None:
        pos = self._positions.setdefault(symbol, Position())
        current = pos.quantity

        # Same direction (or opening from flat): blend the average cost basis.
        if current == 0 or _sign(current) == _sign(signed_qty):
            new_qty = current + signed_qty
            total_cost = pos.avg_price * abs(current) + price * abs(signed_qty)
            pos.avg_price = total_cost / abs(new_qty)
            pos.quantity = new_qty
            return

        # Opposite direction: realize PnL on the quantity that closes the old lot.
        closing_qty = min(abs(signed_qty), abs(current))
        direction = _sign(current)  # +1 closing a long (sell), -1 closing a short (buy)
        pos.realized_pnl += (price - pos.avg_price) * closing_qty * direction

        new_qty = current + signed_qty
        if new_qty == 0:                      # flat: nothing open, basis resets
            pos.quantity = Decimal(0)
            pos.avg_price = Decimal(0)
        elif _sign(new_qty) == _sign(current):  # partial reduce: basis unchanged
            pos.quantity = new_qty
        else:                                  # crossed zero: new lot at trade price
            pos.quantity = new_qty
            pos.avg_price = price

    # ------------------------------------------------------------------ #
    # Queries
    # ------------------------------------------------------------------ #
    def position(self, symbol: str) -> Position:
        return self._positions.get(symbol, Position())

    def average_price(self, symbol: str) -> Decimal | None:
        pos = self._positions.get(symbol)
        return pos.avg_price if pos and pos.quantity != 0 else None

    def realized_pnl(self, symbol: str) -> Decimal:
        pos = self._positions.get(symbol)
        return pos.realized_pnl if pos else Decimal(0)

    def unrealized_pnl(self, symbol: str, mark_price: Decimal) -> Decimal:
        pos = self._positions.get(symbol)
        if not pos or pos.quantity == 0:
            return Decimal(0)
        return (mark_price - pos.avg_price) * pos.quantity

    def total_pnl(self, symbol: str, mark_price: Decimal) -> Decimal:
        pos = self.position(symbol)
        return pos.realized_pnl + pos.dividends + self.unrealized_pnl(symbol, mark_price)

    # ------------------------------------------------------------------ #
    # Corporate actions
    # ------------------------------------------------------------------ #
    def apply_split(self, symbol: str, ratio: Decimal) -> None:
        """Stock split / reverse split. A 2-for-1 split is ratio=2: quantity
        doubles and the cost basis halves, leaving notional and PnL unchanged."""
        if ratio <= 0:
            raise ValueError("split ratio must be positive")
        pos = self._positions.get(symbol)
        if pos is None or pos.quantity == 0:
            return
        pos.quantity *= ratio
        pos.avg_price /= ratio

    def apply_cash_dividend(self, symbol: str, per_share: Decimal) -> None:
        """Cash dividend: a long receives, a short pays (signed by position)."""
        pos = self._positions.get(symbol)
        if pos is None or pos.quantity == 0:
            return
        pos.dividends += per_share * pos.quantity

    def rename_symbol(self, old: str, new: str) -> None:
        """Ticker change / merger: move the position to a new symbol, merging into
        any existing position at `new` via the standard averaging rules."""
        pos = self._positions.pop(old, None)
        if pos is None or pos.quantity == 0:
            return
        if new not in self._positions:
            self._positions[new] = pos
        else:  # merge by replaying as a trade at the old basis
            self._apply(new, pos.quantity, pos.avg_price)
            self._positions[new].realized_pnl += pos.realized_pnl
            self._positions[new].dividends += pos.dividends


def _fmt(value: Decimal | None) -> str:
    return "-" if value is None else f"{value:.4f}"


if __name__ == "__main__":
    D = Decimal
    tracker = PositionTracker()

    print("=== build, average, reduce, cross ===")
    tracker.record(Trade("AAPL", Side.BUY, D(100), D("150.00")))
    tracker.record(Trade("AAPL", Side.BUY, D(50), D("156.00")))
    print("  after 2 buys: qty", tracker.position("AAPL").quantity,
          "avg", _fmt(tracker.average_price("AAPL")))     # qty 150, avg 152.0000

    tracker.record(Trade("AAPL", Side.SELL, D(60), D("160.00")))
    print("  after sell 60@160: qty", tracker.position("AAPL").quantity,
          "avg", _fmt(tracker.average_price("AAPL")),
          "realized", _fmt(tracker.realized_pnl("AAPL")))  # qty 90, avg 152, realized 480
    print("  unrealized @158:", _fmt(tracker.unrealized_pnl("AAPL", D("158.00"))))  # 540

    tracker.record(Trade("AAPL", Side.SELL, D(120), D("161.00")))  # crosses to short
    pos = tracker.position("AAPL")
    print("  after sell 120@161: qty", pos.quantity, "avg", _fmt(tracker.average_price("AAPL")),
          "realized", _fmt(pos.realized_pnl))               # qty -30, avg 161, realized 1290
    print("  unrealized @155:", _fmt(tracker.unrealized_pnl("AAPL", D("155.00"))))  # 180

    print("\n=== corporate actions ===")
    tracker.record(Trade("MSFT", Side.BUY, D(100), D("300.00")))
    tracker.apply_split("MSFT", D(2))   # 2-for-1
    m = tracker.position("MSFT")
    print("  MSFT after 2:1 split: qty", m.quantity, "avg", _fmt(m.avg_price))  # 200, 150
    tracker.apply_cash_dividend("MSFT", D("1.50"))
    print("  MSFT dividends:", _fmt(tracker.position("MSFT").dividends))         # 300
    print("  MSFT total PnL @152:", _fmt(tracker.total_pnl("MSFT", D("152.00"))))  # unreal 400 + div 300
