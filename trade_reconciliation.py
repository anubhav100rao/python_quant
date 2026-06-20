"""
Trade Reconciliation between two systems' trade records.

Two modes:

1. reconcile_by_id  — when both systems share a reliable trade_id. Reports:
       - missing trades        (id in one system but not the other)
       - duplicate trades      (id appearing more than once within a system)
       - quantity mismatches   (same id, different quantity)
       - price mismatches      (same id, different price)

2. reconcile_fuzzy  — the follow-up: no usable trade_id. Match on a composite
   key (symbol, side, quantity) where timestamps fall within a tolerance window.
   When a record has several candidates in the window (multiple possible matches),
   resolve greedily by nearest timestamp and flag the ambiguity.

Money/size use Decimal for exact comparison. Timestamps are seconds (float).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class Trade:
    symbol: str
    side: str               # "BUY" / "SELL"
    quantity: Decimal
    price: Decimal
    timestamp: float
    trade_id: str | None = None


def _fmt(trade: Trade) -> str:
    tid = trade.trade_id if trade.trade_id is not None else "-"
    return (f"{tid} {trade.symbol} {trade.side} qty={trade.quantity} "
            f"px={trade.price} @t={trade.timestamp}")


# --------------------------------------------------------------------------- #
# 1) ID-based reconciliation
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class IdReconciliation:
    matched: list[tuple[Trade, Trade]] = field(default_factory=list)
    missing_in_b: list[Trade] = field(default_factory=list)   # in A, absent from B
    missing_in_a: list[Trade] = field(default_factory=list)   # in B, absent from A
    duplicates_a: dict[str, int] = field(default_factory=dict)
    duplicates_b: dict[str, int] = field(default_factory=dict)
    quantity_mismatches: list[tuple[Trade, Trade]] = field(default_factory=list)
    price_mismatches: list[tuple[Trade, Trade]] = field(default_factory=list)


def _index_by_id(trades: list[Trade]) -> dict[str, list[Trade]]:
    by_id: dict[str, list[Trade]] = defaultdict(list)
    for trade in trades:
        if trade.trade_id is None:
            raise ValueError("reconcile_by_id requires every trade to have a trade_id")
        by_id[trade.trade_id].append(trade)
    return by_id


def reconcile_by_id(system_a: list[Trade], system_b: list[Trade]) -> IdReconciliation:
    a_by, b_by = _index_by_id(system_a), _index_by_id(system_b)
    result = IdReconciliation()

    result.duplicates_a = {tid: len(ts) for tid, ts in a_by.items() if len(ts) > 1}
    result.duplicates_b = {tid: len(ts) for tid, ts in b_by.items() if len(ts) > 1}

    for tid, trades in a_by.items():
        if tid not in b_by:
            result.missing_in_b.extend(trades)
    for tid, trades in b_by.items():
        if tid not in a_by:
            result.missing_in_a.extend(trades)

    for tid in a_by.keys() & b_by.keys():
        ta, tb = a_by[tid][0], b_by[tid][0]  # representative; duplicates flagged above
        qty_off = ta.quantity != tb.quantity
        px_off = ta.price != tb.price
        if qty_off:
            result.quantity_mismatches.append((ta, tb))
        if px_off:
            result.price_mismatches.append((ta, tb))
        if not qty_off and not px_off:
            result.matched.append((ta, tb))
    return result


# --------------------------------------------------------------------------- #
# 2) Fuzzy reconciliation (no reliable trade_id)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class Match:
    a: Trade
    b: Trade
    time_diff: float


@dataclass(slots=True)
class FuzzyReconciliation:
    matched: list[Match] = field(default_factory=list)
    price_mismatches: list[Match] = field(default_factory=list)
    ambiguous: list[tuple[Trade, list[Trade]]] = field(default_factory=list)
    unmatched_a: list[Trade] = field(default_factory=list)
    unmatched_b: list[Trade] = field(default_factory=list)


def reconcile_fuzzy(
    system_a: list[Trade], system_b: list[Trade], window: float
) -> FuzzyReconciliation:
    """Match by (symbol, side, quantity) within +/- `window` seconds. Where a
    record has multiple in-window candidates, pick the nearest in time (greedy,
    one-to-one) and record the ambiguity."""
    def key(t: Trade) -> tuple[str, str, Decimal]:
        return (t.symbol, t.side, t.quantity)

    b_by_key: dict[tuple[str, str, Decimal], list[int]] = defaultdict(list)
    for j, trade in enumerate(system_b):
        b_by_key[key(trade)].append(j)

    result = FuzzyReconciliation()

    # Gather candidate pairs; flag a-records with >1 candidate as ambiguous.
    # Rank key: prefer an equal-price counterpart, then the nearest in time. This
    # avoids cross-pairing two same-symbol/side/qty trades that differ only in
    # price when their timestamps interleave.
    candidates: list[tuple[int, float, int, int]] = []  # (price_off, time_diff, a, b)
    for i, ta in enumerate(system_a):
        in_window = [
            j for j in b_by_key.get(key(ta), [])
            if abs(system_b[j].timestamp - ta.timestamp) <= window
        ]
        if len(in_window) > 1:
            result.ambiguous.append((ta, [system_b[j] for j in in_window]))
        for j in in_window:
            price_off = int(system_b[j].price != ta.price)
            candidates.append((price_off, abs(system_b[j].timestamp - ta.timestamp), i, j))

    # Greedy assignment: best-quality pairs win, one match per record.
    candidates.sort()
    matched_a: set[int] = set()
    matched_b: set[int] = set()
    for _, diff, i, j in candidates:
        if i in matched_a or j in matched_b:
            continue
        matched_a.add(i)
        matched_b.add(j)
        ta, tb = system_a[i], system_b[j]
        match = Match(ta, tb, diff)
        if ta.price != tb.price:        # qty equal by construction; price may differ
            result.price_mismatches.append(match)
        else:
            result.matched.append(match)

    result.unmatched_a = [t for i, t in enumerate(system_a) if i not in matched_a]
    result.unmatched_b = [t for j, t in enumerate(system_b) if j not in matched_b]
    return result


if __name__ == "__main__":
    D = Decimal
    print("=== reconcile by trade_id ===")
    system_a = [
        Trade("AAPL", "BUY", D(100), D("150.00"), 1.0, "T1"),
        Trade("MSFT", "SELL", D(50), D("300.00"), 2.0, "T2"),
        Trade("GOOG", "BUY", D(10), D("2800.00"), 3.0, "T3"),   # qty mismatch vs B
        Trade("TSLA", "BUY", D(20), D("700.00"), 4.0, "T4"),    # price mismatch vs B
        Trade("NVDA", "BUY", D(5), D("500.00"), 5.0, "T5"),     # missing in B
        Trade("AMZN", "SELL", D(7), D("130.00"), 6.0, "T6"),    # duplicated in A
        Trade("AMZN", "SELL", D(7), D("130.00"), 6.0, "T6"),
    ]
    system_b = [
        Trade("AAPL", "BUY", D(100), D("150.00"), 1.0, "T1"),
        Trade("MSFT", "SELL", D(50), D("300.00"), 2.0, "T2"),
        Trade("GOOG", "BUY", D(15), D("2800.00"), 3.0, "T3"),   # qty differs (10 vs 15)
        Trade("TSLA", "BUY", D(20), D("701.00"), 4.0, "T4"),    # price differs
        Trade("AMZN", "SELL", D(7), D("130.00"), 6.0, "T6"),
        Trade("META", "BUY", D(3), D("480.00"), 7.0, "T7"),     # missing in A
    ]
    r = reconcile_by_id(system_a, system_b)
    print("  matched         :", [a.trade_id for a, _ in r.matched])
    print("  missing in B    :", [_fmt(t) for t in r.missing_in_b])
    print("  missing in A    :", [_fmt(t) for t in r.missing_in_a])
    print("  duplicates in A :", r.duplicates_a)
    print("  qty mismatches  :", [(a.trade_id, str(a.quantity), str(b.quantity)) for a, b in r.quantity_mismatches])
    print("  price mismatches:", [(a.trade_id, str(a.price), str(b.price)) for a, b in r.price_mismatches])

    print("\n=== fuzzy reconcile (no trade_id, +/-2s window) ===")
    a2 = [
        Trade("AAPL", "BUY", D(100), D("150.00"), 10.0),
        Trade("AAPL", "BUY", D(100), D("150.05"), 10.5),   # near-dup -> ambiguous match
        Trade("MSFT", "SELL", D(50), D("300.00"), 20.0),   # price differs vs b2
        Trade("GOOG", "BUY", D(10), D("2800.00"), 30.0),   # no counterpart in window
    ]
    b2 = [
        Trade("AAPL", "BUY", D(100), D("150.00"), 11.0),
        Trade("AAPL", "BUY", D(100), D("150.05"), 11.4),
        Trade("MSFT", "SELL", D(50), D("301.00"), 20.5),
        Trade("GOOG", "BUY", D(10), D("2800.00"), 45.0),   # outside the 2s window
    ]
    f = reconcile_fuzzy(a2, b2, window=2.0)
    print("  matched         :", [(m.a.symbol, m.time_diff) for m in f.matched])
    print("  price mismatches:", [(m.a.symbol, str(m.a.price), str(m.b.price)) for m in f.price_mismatches])
    print("  ambiguous (a -> #candidates):", [(_fmt(a), len(c)) for a, c in f.ambiguous])
    print("  unmatched in A  :", [_fmt(t) for t in f.unmatched_a])
    print("  unmatched in B  :", [_fmt(t) for t in f.unmatched_b])
