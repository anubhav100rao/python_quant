"""
feed_reconciliation.py
======================

Reconcile two trade feeds (e.g. an EXCHANGE drop-copy vs. an INTERNAL booking
system) and decide whether they are *equivalent*.

The hard part is that the two feeds are never byte-identical even when they are
logically the same. This module is built around the follow-up requirements:

    1. Messages arrive OUT OF ORDER         -> we re-sort each feed by seq number
                                               before interpreting it.
    2. DUPLICATE messages appear            -> we de-duplicate on a stable key
                                               (msg_id, or full content if the
                                               feed has no ids).
    3. One feed carries CORRECTIONS         -> a correction amends an earlier
                                               trade in-place (by ref id).
    4. One feed carries CANCELS             -> a cancel removes an earlier trade.
    5. TIMESTAMPS differ slightly           -> matched within a time tolerance.
    6. TRADE IDS missing in one feed        -> cross-feed matching NEVER relies
                                               on ids; it matches on economics.
    7. Match key = (symbol, side, price,    -> with price/qty/time tolerances.
       qty) within tolerance
    8. Human-readable MISMATCH REPORT       -> render_report().
    9. 10 MILLION rows                      -> see the "Scaling" section at the
                                               bottom: __slots__ everywhere,
                                               streaming ingestion, and a
                                               symbol-partitioned driver that
                                               bounds peak memory.

Pipeline
--------

    raw messages ──normalize──► effective trades ──reconcile──► result ──► report

    normalize(feed):
        dedupe  ->  sort by seq  ->  fold corrections  ->  apply cancels

    reconcile(exch_trades, intl_trades):
        block by (symbol, side)  ->  greedy nearest-match within tolerance

Design choices worth calling out:

  * Reducing each feed to a *multiset of effective trades* decouples the two
    independent problems: "what did each feed actually say?" (per-feed,
    order/dup/correction/cancel logic) and "do they agree?" (cross-feed, fuzzy
    matching). Neither problem leaks into the other.

  * Cross-feed matching is by economics only, because one feed has no trade ids
    and timestamps drift. Ids/seq are used only *within* a feed.

  * Matching is greedy nearest-neighbour inside a (symbol, side) block. Exact
    multiset matching (a Counter) does not work once tolerances are involved,
    because "150.00" and "150.01" must be allowed to match.
"""

from __future__ import annotations

import bisect
from collections import defaultdict
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Iterable, Iterator, Optional


# ---------------------------------------------------------------------------
# Domain model
# ---------------------------------------------------------------------------

class Side(Enum):
    BUY = "BUY"
    SELL = "SELL"


class MsgType(Enum):
    TRADE = "TRADE"           # a new execution
    CANCEL = "CANCEL"         # removes a prior trade (references it by ref_id)
    CORRECTION = "CORRECTION" # amends a prior trade in place (by ref_id)


@dataclass(slots=True)
class Message:
    """
    One raw wire message from a feed. A feed is just an iterable of these.

    `msg_id`  is the message's own identity (used for de-dup and as a correction
              /cancel target). It may be None for a feed that omits trade ids.
    `ref_id`  is the id of the trade a CANCEL/CORRECTION refers to.
    For a CORRECTION, only the fields being changed need be set; everything left
    as None means "unchanged from the original trade".
    """
    feed: str                       # "EXCH" / "INTL" - which side this came from
    seq: int                        # per-feed monotonic sequence number
    msg_type: MsgType
    symbol: str
    side: Optional[Side] = None
    price: Optional[float] = None
    qty: Optional[float] = None
    timestamp: Optional[float] = None   # epoch seconds
    msg_id: Optional[str] = None
    ref_id: Optional[str] = None        # target for CANCEL / CORRECTION


@dataclass(slots=True)
class Trade:
    """
    An *effective* trade: the net result after a feed's own corrections and
    cancels have been folded in. This is the unit we reconcile across feeds.
    """
    feed: str
    symbol: str
    side: Side
    price: float
    qty: float
    timestamp: float
    source_id: str          # msg_id if present, else a synthetic "seq:<n>"
    n_corrections: int = 0  # how many corrections were applied (for the report)


# ---------------------------------------------------------------------------
# Tolerances
# ---------------------------------------------------------------------------

@dataclass(slots=True)
class Tolerance:
    """
    Matching tolerances. A tolerance of 0 means "must be exactly equal".

    price_tol : absolute price difference allowed (in price units).
    qty_tol   : absolute quantity difference allowed.
    time_tol  : absolute timestamp difference allowed (seconds).
    """
    price_tol: float = 0.0
    qty_tol: float = 0.0
    time_tol: float = 0.0

    def within_price(self, a: float, b: float) -> bool:
        return abs(a - b) <= self.price_tol

    def within_qty(self, a: float, b: float) -> bool:
        return abs(a - b) <= self.qty_tol

    def within_time(self, a: float, b: float) -> bool:
        return abs(a - b) <= self.time_tol


# ---------------------------------------------------------------------------
# Normalization: raw messages  ->  effective trades (per feed)
# ---------------------------------------------------------------------------

@dataclass(slots=True)
class NormalizationStats:
    """Bookkeeping produced while normalizing one feed, surfaced in the report."""
    raw_messages: int = 0
    duplicates_dropped: int = 0
    corrections_applied: int = 0
    cancels_applied: int = 0
    orphan_amendments: int = 0   # correction/cancel whose target was never seen
    live_trades: int = 0


def _dedupe_key(m: Message) -> tuple:
    """
    Key used to collapse duplicate deliveries.

    A re-sent message keeps its msg_id, so (feed, msg_id) is the natural key.
    For a feed with no ids we fall back to full content *including seq* - a true
    re-send repeats the seq, while two genuinely distinct trades differ in seq.
    """
    if m.msg_id is not None:
        return (m.feed, "id", m.msg_id)
    return (m.feed, "content", m.seq, m.msg_type, m.symbol,
            m.side, m.price, m.qty, m.timestamp, m.ref_id)


def _local_id(m: Message) -> str:
    """Within-feed identity of a TRADE (its correction/cancel target handle)."""
    return m.msg_id if m.msg_id is not None else f"seq:{m.seq}"


def normalize_feed(messages: Iterable[Message]) -> tuple[list[Trade], NormalizationStats]:
    """
    Turn one feed's raw messages into the list of effective trades it implies.

    Steps, in order:
      1. De-duplicate (handles re-sends / duplicate delivery).
      2. Sort by seq (handles out-of-order arrival; makes correction/cancel
         application deterministic - an amendment always has a higher seq than
         the trade it amends).
      3. Fold corrections into the trade they reference.
      4. Apply cancels (remove the referenced trade).
    """
    stats = NormalizationStats()

    # --- 1. de-duplicate -----------------------------------------------------
    seen: set[tuple] = set()
    deduped: list[Message] = []
    for m in messages:
        stats.raw_messages += 1
        key = _dedupe_key(m)
        if key in seen:
            stats.duplicates_dropped += 1
            continue
        seen.add(key)
        deduped.append(m)

    # --- 2. restore logical order -------------------------------------------
    # Out-of-order arrival is undone here: seq defines the true order, so a
    # trade is always processed before the correction/cancel that targets it.
    deduped.sort(key=lambda m: m.seq)

    # --- 3 & 4. fold corrections, apply cancels -----------------------------
    trades: dict[str, Trade] = {}   # local_id -> live Trade
    order: list[str] = []           # creation order, for stable output

    for m in deduped:
        if m.msg_type is MsgType.TRADE:
            lid = _local_id(m)
            trades[lid] = Trade(
                feed=m.feed,
                symbol=m.symbol,
                side=_require(m.side, m, "side"),
                price=_require(m.price, m, "price"),
                qty=_require(m.qty, m, "qty"),
                timestamp=_require(m.timestamp, m, "timestamp"),
                source_id=lid,
            )
            order.append(lid)

        elif m.msg_type is MsgType.CORRECTION:
            target = trades.get(m.ref_id)
            if target is None:
                # Correction for a trade we never saw (or already cancelled).
                stats.orphan_amendments += 1
                continue
            # Only non-None fields override; None means "leave unchanged".
            if m.symbol is not None:
                target.symbol = m.symbol
            if m.side is not None:
                target.side = m.side
            if m.price is not None:
                target.price = m.price
            if m.qty is not None:
                target.qty = m.qty
            if m.timestamp is not None:
                target.timestamp = m.timestamp
            target.n_corrections += 1
            stats.corrections_applied += 1

        elif m.msg_type is MsgType.CANCEL:
            if trades.pop(m.ref_id, None) is None:
                stats.orphan_amendments += 1
            else:
                stats.cancels_applied += 1

    live = [trades[lid] for lid in order if lid in trades]
    stats.live_trades = len(live)
    return live, stats


def _require(value, m: Message, fieldname: str):
    """A TRADE must carry the economic fields; fail loudly if one is missing."""
    if value is None:
        raise ValueError(
            f"TRADE message {m.msg_id or m.seq} on feed {m.feed} "
            f"is missing required field '{fieldname}'"
        )
    return value


# ---------------------------------------------------------------------------
# Reconciliation: match effective trades across the two feeds
# ---------------------------------------------------------------------------

@dataclass(slots=True)
class MatchedPair:
    """A trade from each feed that matched, with per-field deltas."""
    exch: Trade
    intl: Trade

    @property
    def price_delta(self) -> float:
        return self.intl.price - self.exch.price

    @property
    def qty_delta(self) -> float:
        return self.intl.qty - self.exch.qty

    @property
    def time_delta(self) -> float:
        return self.intl.timestamp - self.exch.timestamp

    @property
    def is_exact(self) -> bool:
        return (self.price_delta == 0
                and self.qty_delta == 0
                and self.time_delta == 0)


@dataclass(slots=True)
class ReconResult:
    matched: list[MatchedPair] = field(default_factory=list)
    unmatched_exch: list[Trade] = field(default_factory=list)
    unmatched_intl: list[Trade] = field(default_factory=list)
    exch_stats: Optional[NormalizationStats] = None
    intl_stats: Optional[NormalizationStats] = None

    @property
    def exact_matches(self) -> int:
        return sum(1 for p in self.matched if p.is_exact)

    @property
    def tolerance_matches(self) -> int:
        return sum(1 for p in self.matched if not p.is_exact)

    @property
    def is_equivalent(self) -> bool:
        """Equivalent iff nothing is left unmatched on either side."""
        return not self.unmatched_exch and not self.unmatched_intl

    @property
    def verdict(self) -> str:
        if not self.is_equivalent:
            return "NOT EQUIVALENT"
        if self.tolerance_matches:
            return "EQUIVALENT (within tolerance)"
        return "EQUIVALENT (exact)"


def reconcile(exch_trades: list[Trade],
              intl_trades: list[Trade],
              tol: Tolerance) -> ReconResult:
    """
    Match effective trades between the two feeds.

    Blocking: trades can only match within the same (symbol, side), so we bucket
    by that key first. This is both correct (symbol/side never match across) and
    the main scalability lever - it shrinks an O(N*M) all-pairs comparison into
    many tiny per-(symbol,side) comparisons.

    Within a block we greedily match each exchange trade to its *nearest*
    eligible internal trade (closest combined price/qty/time distance), then
    remove that internal trade from the pool. Greedy-nearest is not provably
    optimal but is stable, fast, and more than adequate for reconciliation where
    genuine duplicates at the same economics are rare.
    """
    result = ReconResult()

    # Bucket both sides by the exact blocking key.
    exch_blocks: dict[tuple, list[Trade]] = defaultdict(list)
    intl_blocks: dict[tuple, list[Trade]] = defaultdict(list)
    for t in exch_trades:
        exch_blocks[(t.symbol, t.side)].append(t)
    for t in intl_trades:
        intl_blocks[(t.symbol, t.side)].append(t)

    # Every block key present on either side.
    for key in set(exch_blocks) | set(intl_blocks):
        e_list = exch_blocks.get(key, [])
        i_list = intl_blocks.get(key, [])
        _match_block(e_list, i_list, tol, result)

    return result


def _match_block(e_list: list[Trade],
                 i_list: list[Trade],
                 tol: Tolerance,
                 result: ReconResult) -> None:
    """Greedy nearest-match within one (symbol, side) block."""
    # Sort internal trades by price so we can binary-search the price window.
    i_sorted = sorted(range(len(i_list)), key=lambda j: i_list[j].price)
    i_prices = [i_list[j].price for j in i_sorted]
    used = [False] * len(i_list)

    # Deterministic processing order for the exchange side.
    for e in sorted(e_list, key=lambda t: (t.price, t.qty, t.timestamp)):
        # Candidate internal trades have price within [price - tol, price + tol].
        lo = bisect.bisect_left(i_prices, e.price - tol.price_tol)
        hi = bisect.bisect_right(i_prices, e.price + tol.price_tol)

        best_pos: Optional[int] = None      # index into i_sorted
        best_score = float("inf")
        for pos in range(lo, hi):
            j = i_sorted[pos]
            if used[j]:
                continue
            cand = i_list[j]
            if not tol.within_qty(e.qty, cand.qty):
                continue
            if not tol.within_time(e.timestamp, cand.timestamp):
                continue
            score = _match_score(e, cand, tol)
            if score < best_score:
                best_score = score
                best_pos = pos

        if best_pos is None:
            result.unmatched_exch.append(e)
        else:
            j = i_sorted[best_pos]
            used[j] = True
            result.matched.append(MatchedPair(exch=e, intl=i_list[j]))

    # Any internal trade never claimed is unmatched.
    for j, t in enumerate(i_list):
        if not used[j]:
            result.unmatched_intl.append(t)


def _match_score(a: Trade, b: Trade, tol: Tolerance) -> float:
    """
    Distance between two candidate trades, normalized by each tolerance so the
    three dimensions are comparable. Smaller is a better match. A zero tolerance
    contributes nothing (those fields are already required to be exactly equal).
    """
    score = 0.0
    if tol.price_tol:
        score += abs(a.price - b.price) / tol.price_tol
    if tol.qty_tol:
        score += abs(a.qty - b.qty) / tol.qty_tol
    if tol.time_tol:
        score += abs(a.timestamp - b.timestamp) / tol.time_tol
    return score


# ---------------------------------------------------------------------------
# Human-readable report
# ---------------------------------------------------------------------------

def render_report(result: ReconResult, tol: Tolerance,
                  max_rows: int = 50) -> str:
    """
    Render a human-readable reconciliation report. `max_rows` caps how many
    detail lines are printed per section (essential at 10M-row scale - the
    summary stays bounded, details are truncated with a note).
    """
    out: list[str] = []
    w = out.append

    w("=" * 72)
    w("FEED RECONCILIATION REPORT")
    w("=" * 72)
    w(f"Verdict: {result.verdict}")
    w("")
    w(f"Tolerances: price +/-{tol.price_tol}  qty +/-{tol.qty_tol}  "
      f"time +/-{tol.time_tol}s")
    w("")

    # ---- per-feed normalization summary ------------------------------------
    for name, st in (("EXCHANGE", result.exch_stats),
                     ("INTERNAL", result.intl_stats)):
        if st is None:
            continue
        w(f"[{name}] raw={st.raw_messages}  dupes_dropped={st.duplicates_dropped}"
          f"  corrections={st.corrections_applied}  cancels={st.cancels_applied}"
          f"  orphans={st.orphan_amendments}  ->  live_trades={st.live_trades}")
    w("")

    # ---- match summary -----------------------------------------------------
    w("-" * 72)
    w("SUMMARY")
    w("-" * 72)
    w(f"  matched (exact)         : {result.exact_matches}")
    w(f"  matched (within tol)    : {result.tolerance_matches}")
    w(f"  unmatched on EXCHANGE   : {len(result.unmatched_exch)}")
    w(f"  unmatched on INTERNAL   : {len(result.unmatched_intl)}")
    w("")

    # ---- tolerance matches (matched but not byte-identical) ----------------
    tol_pairs = [p for p in result.matched if not p.is_exact]
    if tol_pairs:
        w("-" * 72)
        w("MATCHED WITHIN TOLERANCE (review - economics agree, fields drift)")
        w("-" * 72)
        for p in tol_pairs[:max_rows]:
            w(f"  {p.exch.symbol:<6} {p.exch.side.value:<4} "
              f"exch={_fmt_trade(p.exch)}  intl={_fmt_trade(p.intl)}")
            w(f"        delta: price={p.price_delta:+.4f} "
              f"qty={p.qty_delta:+.4f} time={p.time_delta:+.3f}s")
        _truncation_note(out, len(tol_pairs), max_rows)
        w("")

    # ---- breaks ------------------------------------------------------------
    if result.unmatched_exch:
        w("-" * 72)
        w("BREAKS: on EXCHANGE but NOT matched on INTERNAL")
        w("-" * 72)
        for t in result.unmatched_exch[:max_rows]:
            w(f"  {_fmt_trade(t)}  (id={t.source_id})")
        _truncation_note(out, len(result.unmatched_exch), max_rows)
        w("")

    if result.unmatched_intl:
        w("-" * 72)
        w("BREAKS: on INTERNAL but NOT matched on EXCHANGE")
        w("-" * 72)
        for t in result.unmatched_intl[:max_rows]:
            w(f"  {_fmt_trade(t)}  (id={t.source_id})")
        _truncation_note(out, len(result.unmatched_intl), max_rows)
        w("")

    w("=" * 72)
    w(f"RESULT: {result.verdict}")
    w("=" * 72)
    return "\n".join(out)


def _fmt_trade(t: Trade) -> str:
    corr = f" (x{t.n_corrections} corr)" if t.n_corrections else ""
    return (f"{t.symbol} {t.side.value} {t.qty:g}@{t.price:g} "
            f"t={t.timestamp:.3f}{corr}")


def _truncation_note(out: list[str], total: int, shown: int) -> None:
    if total > shown:
        out.append(f"  ... and {total - shown} more (truncated)")


# ---------------------------------------------------------------------------
# Top-level convenience
# ---------------------------------------------------------------------------

def reconcile_feeds(exch_messages: Iterable[Message],
                    intl_messages: Iterable[Message],
                    tol: Tolerance) -> ReconResult:
    """End-to-end: normalize both feeds, then reconcile and attach stats."""
    exch_trades, exch_stats = normalize_feed(exch_messages)
    intl_trades, intl_stats = normalize_feed(intl_messages)
    result = reconcile(exch_trades, intl_trades, tol)
    result.exch_stats = exch_stats
    result.intl_stats = intl_stats
    return result


# ---------------------------------------------------------------------------
# Scaling to 10 million rows
# ---------------------------------------------------------------------------
#
# The functions above hold whole feeds in memory. With __slots__ a Trade is a
# few hundred bytes, so ~10M trades is large but feasible on a server. To bound
# peak memory regardless of feed size, partition by symbol and reconcile one
# partition at a time - trades only ever match within a symbol, so a symbol is a
# fully independent reconciliation unit.
#
# `reconcile_partitioned` below shows the in-memory grouping version. For truly
# huge inputs that exceed RAM, the same shape works with an external step: hash
# each message to one of K on-disk buckets by symbol (streaming, O(1) memory),
# then process buckets one by one - each bucket is ~1/K of the data. Both feeds
# must use the *same* hash so a symbol's messages always land in the same bucket
# on both sides.

def reconcile_partitioned(exch_messages: Iterable[Message],
                          intl_messages: Iterable[Message],
                          tol: Tolerance) -> ReconResult:
    """
    Memory-friendlier reconciliation: group messages by symbol and reconcile
    each symbol independently, merging the results. Peak working set is one
    symbol's worth of trades rather than the whole feed.

    (This still buffers the grouping dicts; for inputs larger than RAM, replace
    the in-memory `defaultdict` grouping with the on-disk bucketing described
    above. The per-symbol reconcile call is identical either way.)
    """
    by_symbol_exch: dict[str, list[Message]] = defaultdict(list)
    by_symbol_intl: dict[str, list[Message]] = defaultdict(list)
    for m in exch_messages:
        by_symbol_exch[m.symbol].append(m)
    for m in intl_messages:
        by_symbol_intl[m.symbol].append(m)

    merged = ReconResult(exch_stats=NormalizationStats(),
                         intl_stats=NormalizationStats())

    for symbol in set(by_symbol_exch) | set(by_symbol_intl):
        e_trades, e_stats = normalize_feed(by_symbol_exch.get(symbol, []))
        i_trades, i_stats = normalize_feed(by_symbol_intl.get(symbol, []))
        part = reconcile(e_trades, i_trades, tol)

        merged.matched.extend(part.matched)
        merged.unmatched_exch.extend(part.unmatched_exch)
        merged.unmatched_intl.extend(part.unmatched_intl)
        _accumulate_stats(merged.exch_stats, e_stats)
        _accumulate_stats(merged.intl_stats, i_stats)

    return merged


def _accumulate_stats(acc: NormalizationStats, part: NormalizationStats) -> None:
    acc.raw_messages += part.raw_messages
    acc.duplicates_dropped += part.duplicates_dropped
    acc.corrections_applied += part.corrections_applied
    acc.cancels_applied += part.cancels_applied
    acc.orphan_amendments += part.orphan_amendments
    acc.live_trades += part.live_trades


# ---------------------------------------------------------------------------
# Demo / self-test
# ---------------------------------------------------------------------------

def _demo() -> None:
    """
    A scenario exercising every follow-up:
      * out-of-order seqs           (EXCH seq 4 listed before seq 3)
      * duplicate delivery          (EXCH E1 sent twice; INTL MSFT sent twice)
      * corrections                 (EXCH corrects E1 qty 100 -> 120)
      * cancels                     (EXCH cancels E2)
      * timestamp drift             (INTL timestamps ~0.3s later)
      * missing trade ids           (INTL has no msg_id at all)
      * price drift within tol      (INTL AAPL 149.96 vs EXCH 149.95)
      * genuine breaks              (AAPL qty 75 vs 80; an extra INTL GOOG trade)
    """
    B, S = Side.BUY, Side.SELL

    exch = [
        Message("EXCH", 1, MsgType.TRADE, "AAPL", B, 150.00, 100, 1000.0, msg_id="E1"),
        Message("EXCH", 1, MsgType.TRADE, "AAPL", B, 150.00, 100, 1000.0, msg_id="E1"),  # dup
        Message("EXCH", 2, MsgType.TRADE, "AAPL", S, 150.05, 50,  1001.0, msg_id="E2"),
        # out of order: seq 4 appears before seq 3. A qty correction leaves the
        # execution timestamp unchanged (timestamp=None), so E1 keeps t=1000.0.
        Message("EXCH", 4, MsgType.CORRECTION, "AAPL", qty=120,
                msg_id="E1c", ref_id="E1"),                                # corrects E1 qty
        Message("EXCH", 3, MsgType.TRADE, "MSFT", B, 300.00, 200, 1002.0, msg_id="E3"),
        Message("EXCH", 5, MsgType.TRADE, "AAPL", B, 149.95, 75,  1004.0, msg_id="E4"),
        Message("EXCH", 6, MsgType.CANCEL, "AAPL", ref_id="E2", msg_id="E2x"),  # cancels E2
    ]

    # Internal feed: NO trade ids, timestamps drifted, contains dup + a break.
    intl = [
        Message("INTL", 11, MsgType.TRADE, "MSFT", B, 300.00, 200, 1002.4),
        Message("INTL", 10, MsgType.TRADE, "AAPL", B, 150.00, 120, 1000.3),  # = corrected E1
        Message("INTL", 11, MsgType.TRADE, "MSFT", B, 300.00, 200, 1002.4),  # dup (same seq)
        Message("INTL", 12, MsgType.TRADE, "AAPL", B, 149.96, 80,  1004.2),  # qty break (75 vs 80)
        Message("INTL", 13, MsgType.TRADE, "GOOG", S, 2800.00, 10, 1010.0),  # no counterpart
    ]

    tol = Tolerance(price_tol=0.02, qty_tol=0.0, time_tol=1.0)

    result = reconcile_feeds(exch, intl, tol)
    print(render_report(result, tol))

    # The partitioned driver must produce the same verdict and counts.
    part = reconcile_partitioned(exch, intl, tol)
    assert part.verdict == result.verdict
    assert len(part.matched) == len(result.matched)
    assert len(part.unmatched_exch) == len(result.unmatched_exch)
    assert len(part.unmatched_intl) == len(result.unmatched_intl)

    # Sanity assertions on the worked example:
    #   matched: corrected AAPL (120) + MSFT (200)   -> 2
    #   breaks : EXCH AAPL 75 ; INTL AAPL 80 + GOOG  -> 1 exch, 2 intl
    assert len(result.matched) == 2, result.matched
    assert len(result.unmatched_exch) == 1
    assert len(result.unmatched_intl) == 2
    assert result.verdict == "NOT EQUIVALENT"
    print("\n[self-test] assertions passed")


if __name__ == "__main__":
    _demo()
