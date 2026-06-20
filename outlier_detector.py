"""
Outlier Detector for a Price Stream (data-quality / research tooling).

For each symbol, flag abnormal quotes against a set of rules:
    - price jump  : |price change| vs the previous price exceeds X%
    - z-score     : the price is more than N rolling standard deviations from the
                    rolling mean
    - wide spread : (ask - bid) / mid exceeds a threshold
    - crossed mkt : bid > ask (a hard data error)

Design:
    - OutlierRule    : one detection rule. Stateless; reads the incoming quote,
                       the symbol's RollingStats, and the symbol's config. Returns
                       an Alert or None. New rules drop in without touching the rest.
    - RollingStats   : a fixed-size rolling window per symbol, maintaining mean and
                       std in O(1) via running sums (for the z-score), plus the
                       previous price (for the jump rule) and a sample count (for
                       warmup).
    - OutlierDetector: orchestrates — picks the symbol's config and stats, runs every
                       rule, applies cooldown suppression, then updates the stats.

A key ordering choice: rules are evaluated against the stats *before* the new price
is folded in, so a price is judged against its history, not against a window it has
already polluted.

Follow-ups:
    - rolling z-score        : RollingStats over a bounded window (not all history).
    - warmup period          : rules needing history stay silent until enough
                               samples have accumulated (config.warmup).
    - suppress repeated alerts: per (symbol, rule) cooldown — no alert storms.
    - per-symbol thresholds  : SymbolConfig overrides, with a sensible default.

Timestamps are int nanoseconds (exact, safe for the cooldown arithmetic).
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass, field
from enum import Enum

Symbol = str

NS_PER_SECOND = 1_000_000_000


# =========================================================================== #
# Input + output messages
# =========================================================================== #
@dataclass(frozen=True, slots=True)
class Quote:
    """One market data update. Any field may be absent depending on the feed:
    a trade print has `last` but maybe no book; a quote update has bid/ask."""
    symbol: Symbol
    timestamp_ns: int
    bid: float | None = None
    ask: float | None = None
    last: float | None = None

    @property
    def mid(self) -> float | None:
        if self.bid is not None and self.ask is not None:
            return (self.bid + self.ask) / 2
        return None

    @property
    def reference_price(self) -> float | None:
        """Price used by price-based rules: the trade print if present, else mid."""
        return self.last if self.last is not None else self.mid


class AlertType(Enum):
    PRICE_JUMP = "PRICE_JUMP"
    ZSCORE = "ZSCORE"
    WIDE_SPREAD = "WIDE_SPREAD"
    CROSSED_MARKET = "CROSSED_MARKET"


class Severity(Enum):
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


@dataclass(frozen=True, slots=True)
class Alert:
    type: AlertType
    symbol: Symbol
    timestamp_ns: int
    severity: Severity
    message: str
    value: float  # the offending measurement (pct move, z-score, spread, ...)

    def __str__(self) -> str:
        return f"[{self.severity.value}] {self.type.value} {self.symbol}: {self.message}"


# =========================================================================== #
# Per-symbol configuration (follow-up: per-symbol thresholds)
# =========================================================================== #
@dataclass(frozen=True, slots=True)
class SymbolConfig:
    window_size: int = 50            # rolling-stats window length
    warmup: int = 20                 # min samples before history-based rules fire
    jump_pct: float = 0.05           # 5% bar-over-bar move
    zscore_threshold: float = 3.0    # 3 sigma
    max_spread_pct: float = 0.01     # 1% of mid
    cooldown_ns: int = 5 * NS_PER_SECOND  # suppress same (symbol, rule) within 5s


# =========================================================================== #
# Rolling statistics (core class)
# =========================================================================== #
class RollingStats:
    """Fixed-size rolling window with O(1) mean/std via running sums.

    Tracks the previous price separately (the jump rule needs the immediately
    prior tick, independent of the window) and a sample count (for warmup)."""

    def __init__(self, window_size: int) -> None:
        if window_size < 2:
            raise ValueError("window_size must be >= 2 for a meaningful std")
        self._window: deque[float] = deque(maxlen=window_size)
        self._sum = 0.0
        self._sum_sq = 0.0
        self._last_price: float | None = None

    def update(self, price: float) -> None:
        if len(self._window) == self._window.maxlen:
            # The deque will evict the oldest on append; subtract it from the sums.
            evicted = self._window[0]
            self._sum -= evicted
            self._sum_sq -= evicted * evicted
        self._window.append(price)
        self._sum += price
        self._sum_sq += price * price
        self._last_price = price

    @property
    def count(self) -> int:
        return len(self._window)

    @property
    def last_price(self) -> float | None:
        return self._last_price

    def mean(self) -> float:
        return self._sum / len(self._window)

    def std(self) -> float:
        """Sample standard deviation (ddof=1). Returns 0 if undefined."""
        n = len(self._window)
        if n < 2:
            return 0.0
        mean = self._sum / n
        var = (self._sum_sq - n * mean * mean) / (n - 1)
        return math.sqrt(max(var, 0.0))  # clamp tiny negative float error


# =========================================================================== #
# Rules (core class + implementations)
# =========================================================================== #
class OutlierRule(ABC):
    """A single detection rule. Pure function of (quote, stats, config)."""

    @abstractmethod
    def evaluate(self, quote: Quote, stats: RollingStats, config: SymbolConfig) -> Alert | None: ...


class CrossedMarketRule(OutlierRule):
    """bid > ask is never legitimate — it is a feed/data error."""

    def evaluate(self, quote: Quote, stats: RollingStats, config: SymbolConfig) -> Alert | None:
        if quote.bid is None or quote.ask is None:
            return None
        if quote.bid > quote.ask:
            return Alert(
                AlertType.CROSSED_MARKET, quote.symbol, quote.timestamp_ns,
                Severity.CRITICAL,
                f"crossed book: bid {quote.bid} > ask {quote.ask}",
                value=quote.bid - quote.ask,
            )
        return None


class WideSpreadRule(OutlierRule):
    """An implausibly wide bid-ask spread relative to mid."""

    def evaluate(self, quote: Quote, stats: RollingStats, config: SymbolConfig) -> Alert | None:
        if quote.bid is None or quote.ask is None:
            return None
        mid = quote.mid
        if mid is None or mid <= 0:
            return None
        spread_pct = (quote.ask - quote.bid) / mid
        if spread_pct > config.max_spread_pct:
            return Alert(
                AlertType.WIDE_SPREAD, quote.symbol, quote.timestamp_ns,
                Severity.WARNING,
                f"spread {spread_pct:.2%} > {config.max_spread_pct:.2%}",
                value=spread_pct,
            )
        return None


class PriceJumpRule(OutlierRule):
    """A bar-over-bar move larger than the configured percentage."""

    def evaluate(self, quote: Quote, stats: RollingStats, config: SymbolConfig) -> Alert | None:
        price = quote.reference_price
        prev = stats.last_price
        if price is None or prev is None or prev == 0:
            return None  # need a previous price to compute a move
        move = (price - prev) / prev
        if abs(move) > config.jump_pct:
            return Alert(
                AlertType.PRICE_JUMP, quote.symbol, quote.timestamp_ns,
                Severity.WARNING,
                f"jump {move:+.2%} (prev {prev:.4f} -> {price:.4f})",
                value=move,
            )
        return None


class ZScoreRule(OutlierRule):
    """The price is too many rolling standard deviations from the rolling mean.
    Stays silent until warmup is satisfied (small samples give noisy z-scores)."""

    def evaluate(self, quote: Quote, stats: RollingStats, config: SymbolConfig) -> Alert | None:
        price = quote.reference_price
        if price is None or stats.count < config.warmup:
            return None
        std = stats.std()
        if std <= 0:
            return None  # a flat window -> z-score undefined
        z = (price - stats.mean()) / std
        if abs(z) > config.zscore_threshold:
            return Alert(
                AlertType.ZSCORE, quote.symbol, quote.timestamp_ns,
                Severity.WARNING,
                f"z-score {z:+.2f} > {config.zscore_threshold}",
                value=z,
            )
        return None


# =========================================================================== #
# Detector (orchestrator)
# =========================================================================== #
class OutlierDetector:
    def __init__(
        self,
        rules: list[OutlierRule] | None = None,
        default_config: SymbolConfig | None = None,
    ) -> None:
        # Order matters only for readability of output; rules are independent.
        # Most-severe data error (crossed) first.
        self._rules = rules or [
            CrossedMarketRule(), WideSpreadRule(), PriceJumpRule(), ZScoreRule(),
        ]
        self._default_config = default_config or SymbolConfig()
        self._configs: dict[Symbol, SymbolConfig] = {}
        self._stats: dict[Symbol, RollingStats] = {}
        # Cooldown bookkeeping: last alert time per (symbol, rule type).
        self._last_alert_ns: dict[tuple[Symbol, AlertType], int] = {}

    def configure(self, symbol: Symbol, config: SymbolConfig) -> None:
        self._configs[symbol] = config

    def _config_for(self, symbol: Symbol) -> SymbolConfig:
        return self._configs.get(symbol, self._default_config)

    def _stats_for(self, symbol: Symbol, config: SymbolConfig) -> RollingStats:
        stats = self._stats.get(symbol)
        if stats is None:
            stats = self._stats[symbol] = RollingStats(config.window_size)
        return stats

    def _suppressed(self, symbol: Symbol, alert: Alert, cooldown_ns: int) -> bool:
        """True if an alert of this type fired for this symbol within the cooldown."""
        key = (symbol, alert.type)
        last = self._last_alert_ns.get(key)
        if last is not None and alert.timestamp_ns - last < cooldown_ns:
            return True
        self._last_alert_ns[key] = alert.timestamp_ns
        return False

    def process(self, quote: Quote) -> list[Alert]:
        """Evaluate all rules for one quote and return the (non-suppressed) alerts."""
        config = self._config_for(quote.symbol)
        stats = self._stats_for(quote.symbol, config)

        alerts: list[Alert] = []
        for rule in self._rules:
            # Rules see the stats as of *before* this price is folded in, so a
            # price is judged against its history, not a window it has polluted.
            alert = rule.evaluate(quote, stats, config)
            if alert is not None and not self._suppressed(quote.symbol, alert, config.cooldown_ns):
                alerts.append(alert)

        # Only price-based rules need the rolling stats; update with the reference
        # price after evaluation.
        price = quote.reference_price
        if price is not None:
            stats.update(price)
        return alerts


# =========================================================================== #
# Demo
# =========================================================================== #
if __name__ == "__main__":
    detector = OutlierDetector()
    # Per-symbol override: PENNY is a thin name -> tighter jump, shorter warmup.
    detector.configure("PENNY", SymbolConfig(window_size=10, warmup=5, jump_pct=0.02))

    def quotes_for_aapl() -> list[Quote]:
        feed: list[Quote] = []
        t = 0
        # 25 calm ticks around 150 with small deterministic noise (warmup + stats).
        for i in range(25):
            price = 150 + (0.5 if i % 2 else -0.5)
            feed.append(Quote("AAPL", t, bid=price - 0.01, ask=price + 0.01, last=price))
            t += NS_PER_SECOND
        # A large jump -> PRICE_JUMP and ZSCORE.
        feed.append(Quote("AAPL", t, bid=169.99, ask=170.01, last=170.0)); t += NS_PER_SECOND
        # Another big move 1s later -> within cooldown, PRICE_JUMP suppressed.
        feed.append(Quote("AAPL", t, bid=184.99, ask=185.01, last=185.0)); t += NS_PER_SECOND
        # A wide spread.
        feed.append(Quote("AAPL", t, bid=150.0, ask=160.0, last=None)); t += NS_PER_SECOND
        # A crossed book (data error).
        feed.append(Quote("AAPL", t, bid=161.0, ask=160.0, last=None)); t += NS_PER_SECOND
        return feed

    print("=== AAPL stream ===")
    for q in quotes_for_aapl():
        for alert in detector.process(q):
            print(f"  t={q.timestamp_ns // NS_PER_SECOND:>2}s  {alert}")

    print("\n=== PENNY (per-symbol thresholds: 2% jump, warmup 5) ===")
    t = 0
    penny = [Quote("PENNY", (t := t + NS_PER_SECOND), last=1.00 + 0.001 * (i % 2)) for i in range(6)]
    penny.append(Quote("PENNY", t + NS_PER_SECOND, last=1.05))  # +5% -> trips the 2% rule
    for q in penny:
        for alert in detector.process(q):
            print(f"  {alert}")
