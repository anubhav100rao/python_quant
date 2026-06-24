# Market Data Feed Handler — HLD + LLD Study Guide

> **Prompt:** Design a system that consumes exchange market data, reconstructs order books, and publishes clean snapshots/updates to trading strategies.
>
> This is a canonical Citadel / IMC / Jump / HRT-style design problem. It tests whether you understand networking, sequencing, state reconstruction, the latency-vs-correctness tension, and operational reality — not just data structures.

This guide is organized so you can read it top-to-bottom once, then use the **Interview Q&A** and **Tradeoffs Cheat Sheet** sections as drill material the night before.

---

## Table of Contents

1. [Framing the problem (what to say in the first 3 minutes)](#1-framing)
2. [Requirements & back-of-envelope sizing](#2-requirements)
3. [High-Level Design](#3-hld)
4. [Feed ingestion: TCP vs UDP vs multicast](#4-ingestion)
5. [Wire protocols & why you normalize](#5-protocols)
6. [Sequencing & gap detection](#6-sequencing)
7. [Recovery & replay](#7-recovery)
8. [Normalized internal event format](#8-normalization)
9. [Order book reconstruction (LLD core)](#9-orderbook)
10. [Publisher / subscriber model & the hot path](#10-pubsub)
11. [Latency vs correctness — the central tradeoff](#11-latency-correctness)
12. [Deterministic replay](#12-determinism)
13. [Monitoring & observability](#13-monitoring)
14. [Where Python actually fits](#14-python)
15. [Tradeoffs cheat sheet](#15-tradeoffs)
16. [Interview Q&A (the likely follow-ups)](#16-qa)
17. [Things that separate a strong candidate](#17-signals)

---

<a name="1-framing"></a>

## 1. Framing the problem (first 3 minutes)

Before drawing boxes, scope it out loud. Interviewers grade you on the questions you ask.

**Clarifying questions to ask:**

- **Asset class & venue?** US equities (Nasdaq TotalView-ITCH), futures (CME MDP 3.0 / SBE), options (OPRA — enormous), crypto (WebSocket / FIX)? This drives volume by 3+ orders of magnitude.
- **Book depth needed?** Top-of-book (L1), aggregated depth (L2), or full order-by-order (L3/MBO)? L3 is the hardest and most general.
- **Consumer mix?** Pure latency-sensitive strategies, or also research/backtest/risk/compliance? This forces the hot-path / slow-path split.
- **Single venue or consolidated?** Cross-venue normalization and clock alignment is a whole extra layer.
- **Latency target?** Tick-to-trade in single-digit microseconds (then the hot path isn't Python) vs. "research-grade, completeness over speed."

**One-sentence problem restatement** (say something like this):

> "We ingest a lossy, ordered, high-rate binary feed over multicast; we detect and recover gaps; we normalize heterogeneous exchange messages into one internal event type; we maintain per-symbol order books; and we fan those out to consumers with very different latency/completeness needs — all while being able to deterministically replay any moment for debugging."

That sentence alone signals seniority.

---

<a name="2-requirements"></a>

## 2. Requirements & back-of-envelope sizing

### Functional

- Ingest one or more exchange feeds (incremental updates + periodic snapshots).
- Detect gaps via sequence numbers; recover via retransmission / snapshot / replay.
- Reconstruct and maintain per-symbol order books.
- Publish normalized updates and snapshots to N downstream consumers.
- Persist an append-only capture log for replay and audit.

### Non-functional

- **Correctness:** downstream books must match the exchange's book exactly. A wrong book is worse than a slow book.
- **Low latency on the hot path:** ingestion → normalize → book → publish should add minimal, _bounded_, and _predictable_ latency. Tail latency (p99.9) matters more than mean.
- **Determinism:** same input log ⇒ identical output, for debugging and backtest fidelity.
- **Resilience:** packet loss is normal, not exceptional. Design for it.
- **Observability:** you must be able to answer "was the book correct at 10:32:15.123 yesterday?"

### Sizing (orders of magnitude — know these)

- A single equity venue (e.g., Nasdaq ITCH) can burst to **millions of messages/sec**; daily volumes in the **billions**.
- **OPRA** (US options consolidated) peaks in the **tens of millions of messages/sec** — the canonical "firehose."
- Each message is small (tens of bytes). At, say, 5M msg/s × 50 B ≈ **250 MB/s** ≈ **2 Gbps** sustained — and bursts are far higher than the mean (microbursts). **Design for the burst, not the average.**
- Capture log: at billions of msgs/day × ~50 B, you're writing **hundreds of GB to multiple TB/day** per feed. Compression and partitioning matter.

The key insight from these numbers: **you cannot afford per-message heap allocation, GC pauses, or locks on the hot path** — which is exactly why the hottest stages are usually C++/Rust, and why Python lives on the edges.

---

<a name="3-hld"></a>

## 3. High-Level Design

```
                         ┌──────────────────────────┐
                         │   Exchange (multicast)    │
                         │   Line A     Line B       │   ← redundant feeds
                         └─────┬───────────┬─────────┘
                               │ UDP/mcast │
                         ┌─────▼───────────▼─────────┐
                         │   Feed Handler (per feed) │
                         │  ┌─────────────────────┐  │
                         │  │ NIC / kernel-bypass  │  │   ← DPDK / ef_vi / Onload
                         │  └──────────┬──────────┘  │
                         │  ┌──────────▼──────────┐  │
                         │  │  A/B Line Arbitrator │  │   ← dedupe redundant lines
                         │  └──────────┬──────────┘  │
                         │  ┌──────────▼──────────┐  │
                         │  │ Sequencer / Gap Det. │  │   ← reorder buffer, gap alarm
                         │  └──────────┬──────────┘  │
                         │  ┌──────────▼──────────┐  │
                         │  │     Normalizer       │  │   ← wire → internal event
                         │  └──────────┬──────────┘  │
                         │  ┌──────────▼──────────┐  │
                         │  │  Order Book Builder  │  │   ← per-symbol state
                         │  └──────────┬──────────┘  │
                         └─────────────┼─────────────┘
                                       │
              ┌────────────────────────┼────────────────────────┐
              │                        │                         │
       ┌──────▼──────┐        ┌────────▼────────┐       ┌────────▼────────┐
       │ Market Data │        │  Append-only    │       │   Recovery      │
       │     Bus     │        │   Capture Log   │       │   Channel(s)    │
       │ (hot path)  │        │  (slow path)    │       │ TCP retransmit  │
       └──────┬──────┘        └────────┬────────┘       │ snapshot feed   │
              │                        │                └─────────────────┘
   ┌──────────┼──────────┐            │
   ▼          ▼          ▼            ▼
Strategy    Risk    Smart Order   Research / Backtest / Monitoring / Compliance
(hot)      (hot)     Router          (slow, completeness-first)
```

**Design principles encoded in this diagram:**

1. **Two physical feeds (A/B), arbitrated** — exchanges send identical data on two multicast groups; you take whichever packet arrives first per sequence number. This recovers most single-line losses _for free_ without a round-trip.
2. **Sequencer before normalizer** — never let an out-of-order or duplicate message reach the book. Order first, then interpret.
3. **One internal event format** — every downstream component speaks the normalized event, not the exchange's wire format. Add a new venue ⇒ write one new normalizer, change nothing downstream.
4. **Hot path and slow path diverge at the bus** — the trading path is optimized for latency and may drop/coalesce under stress; the research path reads the durable log and prioritizes completeness.
5. **Capture log is the source of truth for replay** — write raw, sequenced, timestamped bytes _before_ heavy processing so you can reconstruct anything.

---

<a name="4-ingestion"></a>

## 4. Feed ingestion: TCP vs UDP vs multicast

| Transport         | Ordering/Reliability                            | Latency                                              | Fan-out                            | Where used                                                |
| ----------------- | ----------------------------------------------- | ---------------------------------------------------- | ---------------------------------- | --------------------------------------------------------- |
| **TCP unicast**   | Reliable, ordered, retransmits built-in         | Higher, variable (head-of-line blocking on loss)     | 1:1 per consumer (server fans out) | Recovery channels, crypto WebSocket feeds, low-rate feeds |
| **UDP unicast**   | Unreliable, unordered                           | Low                                                  | 1:1                                | Rare for primary feeds                                    |
| **UDP multicast** | Unreliable, unordered, **app-level sequencing** | Lowest, **constant cost regardless of #subscribers** | 1:N at the switch                  | **The standard for exchange primary feeds**               |

**Why exchanges use UDP multicast for the primary feed:**

- **Fairness & scale:** the exchange sends each packet _once_; the network replicates it to all subscribers simultaneously. A TCP fan-out would (a) cost the exchange per-subscriber bandwidth and (b) deliver to subscribers at different times — unfair. Multicast gives everyone the same bytes at (nearly) the same instant.
- **Latency:** no retransmit, no congestion control, no head-of-line blocking. The downside — loss — is pushed to the application, which handles it via sequence numbers and recovery channels.

**The tradeoff multicast forces on you:** you inherit **loss, reordering, and duplication** as your problem. That's the entire reason sections 6 and 7 exist.

**Kernel bypass (mention it, don't over-claim):** real feed handlers often bypass the kernel network stack (DPDK, Solarflare/AMD `ef_vi`, OpenOnload) and use busy-polling instead of interrupts to shave microseconds and reduce jitter. This is a C/C++ world; you'd note it as "where the hot path lives" and that Python sits above it.

---

<a name="5-protocols"></a>

## 5. Wire protocols & why you normalize

Exchanges speak different binary dialects:

- **Nasdaq ITCH** — order-by-order (MBO/L3) add/cancel/execute/replace messages; you build the full book yourself.
- **CME MDP 3.0** — Simple Binary Encoding (SBE), incremental refresh + periodic snapshot ("natural refresh") for recovery; aggregated depth.
- **FIX / FAST** — FAST is a compressed templated form of FIX used for some market data; verbose FIX is more common for order entry and recovery.
- **Crypto** — JSON/WebSocket (Coinbase, Binance) or FIX; far lower rates, but you still sequence and snapshot.

**Why a Normalizer exists:** you do _not_ want strategy code that knows about ITCH message type `'A'` vs CME template IDs. You define **one internal event type** and write a per-venue translator. Benefits:

- Add a venue ⇒ one new normalizer, zero downstream churn.
- Consumers get uniform fields: side, price, size, sequence, exchange timestamp, receive timestamp, symbol.
- You can unit-test normalization in isolation (Python is great for this — see §14).

**Two universal rules for the normalized layer:**

1. **Prices as fixed-point integers, never floats.** `$100.25` with a 4-decimal scale → integer `1002500`. Floating point breaks equality, ordering, and determinism. This is a _frequent_ interview gotcha.
2. **Carry two timestamps on every event:** the **exchange timestamp** (when the venue says it happened) and the **receive timestamp** (when your NIC saw it). The gap between them is your network/processing latency; you need both for monitoring and forensic replay.

---

<a name="6-sequencing"></a>

## 6. Sequencing & gap detection

Every message carries a monotonically increasing **sequence number** per feed (or per channel/partition). The sequencer's job: deliver a **strictly in-order, de-duplicated** stream to the normalizer.

Three cases for an incoming sequence `s` against expected `E`:

| Condition | Meaning                                          | Action                                                         |
| --------- | ------------------------------------------------ | -------------------------------------------------------------- |
| `s == E`  | In order                                         | Process, `E += 1`, then drain any buffered contiguous messages |
| `s < E`   | Duplicate / late (often from the other A/B line) | **Drop**                                                       |
| `s > E`   | **Gap** — we're missing `[E, s)`                 | Buffer `s`, start a gap timer / request recovery               |

> **Golden rule: never blindly process out-of-order messages.** Applying a delete for an order you never saw added, or an execute before its add, corrupts the book silently. A corrupt book that _looks_ fine is the worst outcome.

### Reorder buffer behavior

When `s > E`, you have a choice with a latency/correctness tradeoff:

- **Wait briefly** (a few hundred µs) — the missing packet may simply be reordered in the network and arrive momentarily (or come on the B line). Cheap, no round-trip.
- **If it doesn't arrive within the gap window**, trigger active recovery (§7).
- **Bound the buffer.** If the gap grows beyond a threshold, you've fallen too far behind to catch up incrementally — drop to a **snapshot resync** instead of buffering unboundedly.

### Reference implementation

```python
class GapTooLarge(Exception):
    """Raised when the reorder buffer exceeds capacity — escalate to snapshot recovery."""
    def __init__(self, expected: int, received: int):
        super().__init__(f"gap too large: expected={expected}, received={received}")
        self.expected = expected
        self.received = received


class Sequencer:
    """
    Delivers a strictly in-order, de-duplicated message stream.
    Buffers future messages across a gap and drains them once the hole is filled.
    """
    def __init__(self, expected_seq: int = 1, max_buffer: int = 4096):
        self.expected = expected_seq
        self.buffer: dict[int, object] = {}   # seq -> raw msg, for seq > expected
        self.max_buffer = max_buffer
        self.gap_open_since: int | None = None  # recv_ts (ns) when the current gap opened

    def process(self, seq: int, msg, recv_ts: int) -> list:
        """Returns the list of messages now deliverable, in order. May be empty."""
        if seq < self.expected:
            return []  # duplicate or stale (e.g., from the redundant line) -> drop

        if seq == self.expected:
            out = [msg]
            self.expected += 1
            # Drain contiguous buffered messages that were waiting on this hole.
            while self.expected in self.buffer:
                out.append(self.buffer.pop(self.expected))
                self.expected += 1
            self.gap_open_since = None
            return out

        # seq > self.expected  ->  there is a gap [self.expected, seq)
        if seq not in self.buffer:
            self.buffer[seq] = msg
        if self.gap_open_since is None:
            self.gap_open_since = recv_ts
        if len(self.buffer) > self.max_buffer:
            raise GapTooLarge(self.expected, seq)  # caller escalates to snapshot resync
        return []

    def gap_age_ns(self, now_ts: int) -> int:
        """How long the current gap has been open; caller uses this to time recovery."""
        return 0 if self.gap_open_since is None else now_ts - self.gap_open_since
```

### A/B line arbitration (dedupe across redundant feeds)

```python
from collections import deque

class LineArbitrator:
    """
    Exchanges publish identical data on two multicast lines (A and B).
    Take whichever copy of each sequence number arrives first; drop the second.
    A windowed 'seen' set bounds memory (sequence numbers only ever advance).
    """
    def __init__(self, window: int = 1 << 16):
        self.seen: set[int] = set()
        self.order: deque[int] = deque()
        self.window = window

    def accept(self, seq: int) -> bool:
        """True if this is the first time we've seen `seq` (process it); False = duplicate."""
        if seq in self.seen:
            return False
        self.seen.add(seq)
        self.order.append(seq)
        if len(self.order) > self.window:
            self.seen.discard(self.order.popleft())
        return True
```

**Interview-ready summary:** A/B arbitration recovers loss with _zero_ latency cost (no round-trip) for the common case of a single dropped packet on one line. The sequencer's reorder buffer handles small reorderings. Active recovery (next section) is the fallback when both lines lose the same packet or the gap is large.

---

<a name="7-recovery"></a>

## 7. Recovery & replay

When a gap can't be filled passively, you have three escalating recovery mechanisms:

### 1. Retransmission request (point-to-point TCP)

Request a specific sequence range from a **retransmission server** over a reliable TCP channel. Good for small, recent gaps. Costs a round-trip; the server may rate-limit you (recovery bandwidth is scarce and shared).

### 2. Snapshot / refresh feed

The exchange periodically publishes **full book snapshots** (e.g., CME's "natural refresh" cycle, or a separate snapshot multicast channel). To resync after a large gap:

- Subscribe to the snapshot channel.
- Buffer live incremental updates while you wait.
- When a snapshot for sequence `S` arrives, **clear the book**, apply the snapshot, then apply buffered incrementals with `seq > S`.
- Resume normal incremental processing.

This is the **standard "fell too far behind" recovery** and why your book builder must support a `CLEAR` + `SNAPSHOT` path, not just incremental deltas.

### 3. Replay from local capture log

For _historical_ debugging (not live recovery), replay your append-only capture log through the same pipeline. This is also how backtests and "what did the book look like at 10:32:15?" forensics work (§12).

### State machine (per symbol or per channel)

```
        ┌──────────┐  gap detected & unfillable   ┌────────────┐
        │  NORMAL  │ ───────────────────────────▶ │ RECOVERING │
        │(increments│                              │(buffer live,│
        │ applied)  │ ◀─────────────────────────── │ await snap) │
        └──────────┘   snapshot applied + buffered └────────────┘
              ▲          incrementals drained             │
              │                                            │
              └────────── book marked STALE while ─────────┘
                          recovering (don't trade on it)
```

**Critical point for consumers:** while a symbol is `RECOVERING`, its book is **stale/untrusted**. Publish a status flag so strategies stop quoting that symbol rather than trading on a known-incomplete book. _Latency is useless if you trade on a wrong book._

---

<a name="8-normalization"></a>

## 8. Normalized internal event format

One discriminated-union event type that all venues map into and all consumers read:

```python
from dataclasses import dataclass
from enum import IntEnum

class EventType(IntEnum):
    ADD      = 1   # new resting order (L3) or new/updated price level (L2)
    MODIFY   = 2   # size change (partial cancel, replace)
    DELETE   = 3   # order/level removed
    EXECUTE  = 4   # resting order (partially) filled
    TRADE    = 5   # an actual trade print (may be separate from book deltas)
    SNAPSHOT = 6   # full-book refresh entry (used during recovery)
    CLEAR    = 7   # wipe the book (start of snapshot, or session reset)
    STATUS   = 8   # trading halt, auction, book stale/recovered, etc.

class Side(IntEnum):
    BID = 1
    ASK = 2

@dataclass(frozen=True, slots=True)
class MarketEvent:
    seq: int            # per-feed sequence number (post-arbitration, in order)
    exchange_ts: int    # nanoseconds since epoch, from the venue
    recv_ts: int        # nanoseconds, our NIC/capture timestamp
    symbol: str
    event_type: EventType
    side: Side | None = None
    price: int = 0      # FIXED-POINT integer (price * 10**scale). Never a float.
    size: int = 0
    order_id: int = 0   # L3 only; identifies the resting order
```

Notes worth saying aloud:

- `frozen=True, slots=True` → immutable, low-overhead events. Immutability also helps determinism and safe fan-out to multiple consumers.
- Keep the event **flat and fixed-shape** — no nested dicts on the hot path. Predictable layout = predictable performance (and trivially serializable into the capture log).
- The same event type serves both incremental updates and snapshot entries; the book builder branches on `event_type`.

---

<a name="9-orderbook"></a>

## 9. Order book reconstruction (LLD core)

This is where the LLD depth gets tested. Know **L2 vs L3** cold and be able to code at least one.

### Book levels

- **L1 (top of book):** best bid / best ask + sizes. Trivial state, but you still need the full book underneath to maintain it correctly as levels change.
- **L2 (price-aggregated / MBP):** per price level, the total size. You get deltas like "level @ 100.25 now has size 500."
- **L3 (order-by-order / MBO):** every individual resting order with an `order_id`. You get add/cancel/execute/replace per order and **aggregate up to L2 yourself**. Most general, most work, required for ITCH-style feeds.

### Data-structure choice (the key tradeoff)

You need: fast best-bid/best-ask, fast insert/delete at arbitrary price, ordered iteration for depth.

| Structure                          | Best bid/ask       | Insert/Delete      | Iterate depth | Notes                                                                                       |
| ---------------------------------- | ------------------ | ------------------ | ------------- | ------------------------------------------------------------------------------------------- |
| **Sorted tree / `SortedDict`**     | O(1) (peek end)    | O(log n)           | O(k) in order | Practical default in Python (`sortedcontainers`)                                            |
| **Two heaps**                      | O(1)               | O(log n) amortized | hard          | Awkward for deletes/modifies; rarely used for full books                                    |
| **Flat price array (price→index)** | O(1)               | O(1)               | O(range)      | Used in real HFT books when the price range is bounded/known; cache-friendly, no allocation |
| **Hash map of levels**             | O(n) unless cached | O(1)               | unordered     | Needs a separate structure for ordering                                                     |

In C++ HFT, the array-of-price-buckets approach (direct-indexed by ticks from a reference price) often wins because it's allocation-free and cache-friendly. In Python, `SortedDict` is the pragmatic choice and the one to show.

### L2 order book (price-aggregated)

```python
from sortedcontainers import SortedDict

class L2OrderBook:
    """Aggregated-by-price book. Bids and asks each map price -> total size."""
    def __init__(self, symbol: str):
        self.symbol = symbol
        self.bids = SortedDict()   # price(int) -> size; best bid = max key
        self.asks = SortedDict()   # price(int) -> size; best ask = min key
        self.last_seq = 0
        self.stale = False         # set True while recovering

    def apply(self, side: Side, price: int, size: int) -> None:
        book = self.bids if side == Side.BID else self.asks
        if size == 0:
            book.pop(price, None)   # level removed
        else:
            book[price] = size      # add or replace level total

    def best_bid(self):
        return self.bids.peekitem(-1) if self.bids else None   # (price, size) highest
    def best_ask(self):
        return self.asks.peekitem(0) if self.asks else None    # (price, size) lowest

    def is_crossed(self) -> bool:
        bb, ba = self.best_bid(), self.best_ask()
        return bb is not None and ba is not None and bb[0] >= ba[0]

    def clear(self) -> None:
        self.bids.clear(); self.asks.clear()

    def top_n(self, n: int):
        bids = [self.bids.peekitem(-1 - i) for i in range(min(n, len(self.bids)))]
        asks = [self.asks.peekitem(i)      for i in range(min(n, len(self.asks)))]
        return bids, asks
```

### L3 order book (order-by-order, with L2 aggregation)

```python
from collections import OrderedDict
from sortedcontainers import SortedDict

class Order:
    __slots__ = ("order_id", "side", "price", "size")
    def __init__(self, order_id, side, price, size):
        self.order_id, self.side, self.price, self.size = order_id, side, price, size

class PriceLevel:
    """FIFO queue of resting orders at one price; preserves time priority."""
    __slots__ = ("price", "orders", "total_size")
    def __init__(self, price: int):
        self.price = price
        self.orders: "OrderedDict[int, Order]" = OrderedDict()  # order_id -> Order
        self.total_size = 0
    def add(self, o: Order):
        self.orders[o.order_id] = o; self.total_size += o.size
    def remove(self, o: Order):
        del self.orders[o.order_id]; self.total_size -= o.size
    def resize(self, o: Order, new_size: int):
        self.total_size += (new_size - o.size); o.size = new_size

class L3OrderBook:
    """
    Full order-by-order book. order_id -> Order for O(1) cancel/modify/execute;
    price-sorted level maps for best bid/ask and depth aggregation.
    """
    def __init__(self, symbol: str):
        self.symbol = symbol
        self.orders: dict[int, Order] = {}
        self.bid_levels = SortedDict()   # price -> PriceLevel
        self.ask_levels = SortedDict()   # price -> PriceLevel
        self.last_seq = 0
        self.stale = False

    def _levels(self, side: Side) -> SortedDict:
        return self.bid_levels if side == Side.BID else self.ask_levels

    def add(self, order_id, side, price, size):
        o = Order(order_id, side, price, size)
        self.orders[order_id] = o
        levels = self._levels(side)
        lvl = levels.get(price)
        if lvl is None:
            lvl = levels[price] = PriceLevel(price)
        lvl.add(o)

    def cancel(self, order_id):
        o = self.orders.pop(order_id, None)
        if o is None:
            return  # cancel for an unknown order => we have a gap/corruption; flag it
        levels = self._levels(o.side)
        lvl = levels[o.price]
        lvl.remove(o)
        if lvl.total_size == 0:
            del levels[o.price]

    def modify(self, order_id, new_price, new_size):
        # A price change loses time priority -> model as cancel + re-add.
        o = self.orders.get(order_id)
        if o is None:
            return
        if new_price != o.price:
            self.cancel(order_id)
            self.add(order_id, o.side, new_price, new_size)
        else:
            self._levels(o.side)[o.price].resize(o, new_size)

    def execute(self, order_id, exec_size):
        o = self.orders.get(order_id)
        if o is None:
            return
        if exec_size >= o.size:
            self.cancel(order_id)              # fully filled, leaves the book
        else:
            self._levels(o.side)[o.price].resize(o, o.size - exec_size)

    def best_bid(self):
        return self.bid_levels.peekitem(-1)[1] if self.bid_levels else None
    def best_ask(self):
        return self.ask_levels.peekitem(0)[1] if self.ask_levels else None

    def is_crossed(self) -> bool:
        b, a = self.best_bid(), self.best_ask()
        return b is not None and a is not None and b.price >= a.price

    def clear(self):
        self.orders.clear(); self.bid_levels.clear(); self.ask_levels.clear()
```

### Dispatcher: applying normalized events to the book

```python
class BookBuilder:
    def __init__(self):
        self.books: dict[str, L3OrderBook] = {}

    def book(self, symbol: str) -> L3OrderBook:
        b = self.books.get(symbol)
        if b is None:
            b = self.books[symbol] = L3OrderBook(symbol)
        return b

    def apply(self, ev: MarketEvent):
        b = self.book(ev.symbol)
        # Sequence is already in-order (sequencer guarantees it); assert as a safety net.
        if ev.seq <= b.last_seq and ev.event_type not in (EventType.SNAPSHOT, EventType.CLEAR):
            return  # defensive: stale/duplicate slipped through
        et = ev.event_type
        if et == EventType.CLEAR:
            b.clear(); b.stale = True
        elif et == EventType.SNAPSHOT:
            b.add(ev.order_id, ev.side, ev.price, ev.size)
        elif et == EventType.ADD:
            b.add(ev.order_id, ev.side, ev.price, ev.size)
        elif et == EventType.DELETE:
            b.cancel(ev.order_id)
        elif et == EventType.MODIFY:
            b.modify(ev.order_id, ev.price, ev.size)
        elif et == EventType.EXECUTE:
            b.execute(ev.order_id, ev.size)
        elif et == EventType.STATUS:
            b.stale = (ev.size == 0)  # encode recovered/stale however you choose
        b.last_seq = ev.seq
        if b.is_crossed():
            self._flag_crossed(b, ev)   # alarm: data error or our bug — never normal

    def _flag_crossed(self, book, ev):
        # increment a metric, log seq + timestamps; a persistently crossed book is a red flag
        ...
```

**Things to call out while coding:**

- `cancel`/`execute`/`modify` for an **unknown `order_id`** means you missed its `add` — i.e. a gap. Don't silently ignore; increment a counter and consider triggering resync.
- A **price-changing modify loses time priority**, so model it as cancel+re-add (FIFO position resets). Size-only decreases usually keep priority.
- **Crossed book** (best bid ≥ best ask) is never normal steady state — it signals data loss, a normalization bug, or a transient you must handle. Detect and alarm.
- Use `__slots__` and integer prices for memory/perf and determinism.

---

<a name="10-pubsub"></a>

## 10. Publisher / subscriber model & the hot path

After the book updates, you fan out to consumers with **wildly different SLAs**. The architecture must not let a slow consumer slow down a fast one.

### The cardinal rule: never let a slow consumer back-pressure the hot path

If your strategy thread blocks because the research logger's disk is slow, you've coupled latency to your slowest consumer. Decouple them.

**Hot path (strategies, risk, SOR):**

- In-process, single writer → many readers via a **bounded ring buffer** (LMAX Disruptor pattern). Pre-allocated slots, no per-message allocation, no locks (memory-ordering / sequence-counter based).
- **Drop or coalesce, never block.** If a reader falls behind, it either skips to the latest (conflation — fine for "I only need the current top of book") or is considered failed. The writer never waits.
- Often **shared memory** so multiple processes read the same book without copies.

**Slow path (research, backtest, compliance, monitoring):**

- Read from the **durable append-only capture log**, not the live ring. Completeness over latency. They can lag seconds/minutes and replay at their own pace.

### Conflation vs. full stream

- **Conflating consumer:** "give me the latest book; I don't care about every intermediate tick." You can collapse N updates into the latest snapshot per symbol. Lower load, lossy by design.
- **Full-stream consumer:** "I need every event in order." Required for accurate backtests and for L3 reconstruction. Served from the log.

### Sketch (illustrative — real hot path is lock-free C++)

```python
class RingBuffer:
    """
    Single-producer / multi-consumer conflatable ring.
    Producer never blocks; slow readers that fall outside the window observe a 'gap'
    and resync from the latest snapshot. (Illustrative — Python has GIL/alloc costs;
    a production hot path is a lock-free C++/Rust Disruptor in shared memory.)
    """
    def __init__(self, capacity: int = 1 << 16):
        self.capacity = capacity
        self.slots = [None] * capacity
        self.seq = 0  # monotonic write counter; published last

    def publish(self, event) -> None:
        idx = self.seq % self.capacity
        self.slots[idx] = event
        self.seq += 1            # publish AFTER the write is visible

    def read_from(self, reader_seq: int):
        """Returns (events, new_reader_seq). If reader fell too far behind -> signal resync."""
        if self.seq - reader_seq > self.capacity:
            return None, self.seq          # overrun: reader must resync from snapshot
        out = []
        while reader_seq < self.seq:
            out.append(self.slots[reader_seq % self.capacity])
            reader_seq += 1
        return out, reader_seq
```

**Ensuring all consumers see the same book:** publish updates **in sequence order** through a single authoritative builder, and stamp each published update with the source `seq`. Every consumer applies the same ordered events, so they converge to identical state. For consumers that want full snapshots, publish a snapshot + a sequence number and let them apply incrementals with `seq >` that. _Determinism (§12) is what guarantees agreement._

---

<a name="11-latency-correctness"></a>

## 11. Latency vs correctness — the central tradeoff

This is the philosophical heart of the problem and where senior signal shows up. State the tension explicitly:

> **You can be fast, or you can be sure. The art is choosing per-consumer where on that spectrum to sit, and degrading safely.**

| Decision             | Latency-first choice                                            | Correctness-first choice                            |
| -------------------- | --------------------------------------------------------------- | --------------------------------------------------- |
| Gap on the hot path  | Publish "stale" flag, keep trading other symbols, recover async | Stop and resync before publishing anything          |
| Reorder buffer wait  | Short window, then move on                                      | Longer window to maximize passive recovery          |
| Slow consumer behind | Conflate / drop                                                 | Block & guarantee delivery (only ever on slow path) |
| Book during recovery | Mark stale, let strategy decide                                 | Suppress entirely until resynced                    |
| Crossed book         | Publish + flag, let strategy ignore                             | Halt symbol until clean                             |

**Key principles to articulate:**

- **A wrong book is worse than a slow book.** Trading on a corrupted book loses money with certainty; being slow loses opportunity. So the hot path _fails safe_: when in doubt, mark stale and stop quoting that symbol — don't guess.
- **Latency must be bounded and predictable, not just low.** A p50 of 1µs with a p99.9 of 5ms is often worse than a steady 10µs. Tail latency and jitter are what kill strategies. This is the deepest reason GC'd, allocating languages (and the GIL) are avoided on the hot path.
- **Push correctness work off the hot path.** Validation, completeness checks, and heavy analytics run on the slow path against the log, so they never add latency to live trading.

---

<a name="12-determinism"></a>

## 12. Deterministic replay

**Goal:** feeding the same captured input through the same code yields **bit-identical** output. This underpins debugging ("reproduce yesterday's bad book"), backtesting fidelity, and regression testing.

**What you capture (append-only, write before heavy processing):**

- Raw wire bytes (or post-arbitration sequenced bytes)
- The per-feed sequence number
- **Receive timestamp** (your clock) **and** exchange timestamp
- Enough to reconstruct _exactly_ what arrived and when

**What breaks determinism (and how to avoid it):**

- **Wall-clock branching:** if book logic does `if time.now() - exchange_ts > X` and behaves differently, replay won't match live. → Make book mutation a **pure function of the event stream**; keep timing decisions (recovery timers) in a separate, replay-aware layer.
- **Nondeterministic ordering:** multi-threaded application of events. → Apply book mutations **single-threaded in sequence order**; parallelize only across independent symbols/partitions, never within a book.
- **Hash/iteration order, floats, RNG, dict ordering across versions.** → Fixed-point integers, stable sorted structures, no randomness on the path.
- **Map non-determinism in recovery:** snapshot timing differs on replay. → Capture _which_ snapshot was used and at what sequence, so replay reproduces the same resync.

**Replay harness:**

```python
def replay(log_path: str, builder: "BookBuilder", normalizer):
    """Drive the exact same pipeline offline from a capture log."""
    for raw, seq, recv_ts, exch_ts in read_capture_log(log_path):  # in capture order
        for ev in normalizer.normalize(raw, seq, recv_ts, exch_ts):
            builder.apply(ev)   # identical code path as live
    return builder
```

The point an interviewer wants to hear: **the live pipeline and the replay pipeline must be the _same code_.** If replay uses a different book builder than live, your "reproduction" proves nothing.

---

<a name="13-monitoring"></a>

## 13. Monitoring & observability

You must detect problems _before_ a strategy trades on bad data. Key signals:

| Metric / Alarm                           | What it catches                  | Why it matters                                 |
| ---------------------------------------- | -------------------------------- | ---------------------------------------------- |
| **Dropped/gap count** per feed           | Packet loss, falling behind      | Rising drops ⇒ recovery storms, stale books    |
| **Recovery events & duration**           | How often/long symbols are stale | Frequent resyncs ⇒ network or capacity problem |
| **Crossed/locked book count**            | Data error or builder bug        | Should be ~0 in steady state                   |
| **Stale book age** per symbol            | Time since last valid update     | A book that hasn't updated may be wedged       |
| **Exchange-ts → recv-ts latency**        | Network/processing delay         | The core "are we keeping up?" signal           |
| **Internal stage latency (NIC→publish)** | Hot-path jitter                  | Watch p99 / p99.9, not just mean               |
| **Sequence continuity check**            | Silent corruption                | Independent audit that no hole was processed   |
| **Throughput vs capacity headroom**      | Microburst risk                  | You must survive bursts >> mean                |

**Operational practices:**

- **Heartbeats/idle detection:** many feeds send heartbeats; absence ⇒ feed down, not "quiet market."
- **Book consistency audits** on the slow path: re-derive L2 from L3 and compare; reconcile against exchange end-of-day or snapshot.
- **Forensic answer to "bad book at 10:32:15":** pull the capture log window, replay deterministically, diff against the published book, and find the first divergent sequence number. This is _the_ debugging workflow and a great thing to describe end-to-end in the interview (see Q&A).

---

<a name="14-python"></a>

## 14. Where Python actually fits

For a **Python quant-dev** role, be precise and honest about Python's place. The strong answer is "Python everywhere except the few microseconds that must be C++/Rust."

**Python is the right tool for:**

- **Research & backtesting consumers** — replay the capture log, reconstruct books, compute signals. `pandas` / `polars` / `pyarrow` / `numpy` for vectorized analytics; `DuckDB` over Parquet capture logs.
- **Validation & reconciliation** — re-derive books, check sequence continuity, compare L3→L2, reconcile against snapshots. Correctness work that lives off the hot path.
- **Monitoring & control plane** — metrics, alerting, dashboards, feed health, deploy/config. I/O-bound; `asyncio` fits well.
- **Prototyping the book/normalizer logic** — write and unit-test the state machine in Python first (clear, fast to iterate), then port the hot path to C++/Rust if latency demands.
- **Tooling** — replay harnesses, capture inspectors, conformance tests against exchange specs.

**Python is _not_ the tool for the hottest path, and you should say why:**

- **The GIL** serializes bytecode execution across threads — no true multi-core parallelism for CPU-bound hot-path work in one process. (Free-threaded / no-GIL CPython is emerging but not the default story for HFT.)
- **GC and per-object allocation** introduce **non-deterministic pauses and jitter** — exactly what tail-latency-sensitive paths can't tolerate.
- **Interpreter overhead** per message is far above the C++ budget when you're processing millions of msgs/sec at single-digit-µs latency.

**How Python coexists with a C++/Rust hot path:**

- Hot feed handler in **C++/Rust** writes the capture log and publishes to **shared memory**; Python consumers `mmap` and read for research/monitoring.
- **Bindings:** `pybind11` / Cython / `PyO3` to call the fast book builder from Python for backtests, getting the _same_ logic without reimplementing it (also helps determinism — one implementation).
- **Multiprocessing + shared memory** (`multiprocessing.shared_memory`) to sidestep the GIL when you need parallel Python consumers.
- For pure-Python speedups where appropriate: `numpy`/`polars` vectorization, `numba`, or moving inner loops to a compiled extension.

**The crisp interview line:** _"Python owns research, replay, validation, monitoring, and backtesting — the completeness-first, latency-tolerant world. The few microseconds of NIC-to-publish hot path live in C++/Rust with kernel bypass and shared memory; Python reads the same captured data and (via bindings) the same book logic, so research and production stay consistent."_

---

<a name="15-tradeoffs"></a>

## 15. Tradeoffs cheat sheet

| Axis              | Option A                                 | Option B                               | When to pick which                                                |
| ----------------- | ---------------------------------------- | -------------------------------------- | ----------------------------------------------------------------- |
| Transport         | UDP multicast (low latency, lossy)       | TCP (reliable, slower)                 | Multicast for primary feed; TCP for recovery/low-rate             |
| Recovery          | Passive (A/B + reorder buffer)           | Active (retransmit / snapshot)         | Passive first (no round-trip); active when gap is large/old       |
| Book level        | L2 aggregated (less state)               | L3 order-by-order (full detail)        | L3 if the feed is MBO or you need queue position; else L2         |
| Book structure    | `SortedDict` / tree (general)            | Flat price array (fast, bounded range) | Array in C++ HFT with known range; SortedDict in Python           |
| Consumer delivery | Conflate/drop (latency)                  | Guaranteed full stream (completeness)  | Conflate on hot path; full stream from log for research           |
| Hot path language | C++/Rust (µs, no GC)                     | Python (productivity)                  | C++/Rust for the µs path; Python for everything else              |
| Gap handling      | Wait briefly then proceed                | Block until filled                     | Hot path waits-then-flags-stale; research blocks for completeness |
| Threading         | Single-threaded per book (deterministic) | Parallel within book (fast, racy)      | Single-threaded per book; parallelize across symbols              |
| Price repr        | Fixed-point int (exact, deterministic)   | Float (convenient, dangerous)          | **Always fixed-point integers**                                   |
| Stale book policy | Mark stale, keep trading others          | Halt everything                        | Per-symbol stale flag; halt only the affected symbol              |

---

<a name="16-qa"></a>

## 16. Interview Q&A (the likely follow-ups)

**Q: What happens if packet 105 arrives before 104?**
You do **not** process 105. The sequencer sees `seq(105) > expected(104)`, so it **buffers 105** and opens a gap. You wait a short, bounded window — 104 may simply be reordered in the network or arrive on the redundant B line. When 104 arrives, you process it, then **drain** 105 (and any further contiguous buffered messages) in order. If 104 doesn't arrive within the gap window, you escalate to active recovery (retransmit or snapshot). The invariant: **the book only ever sees a strictly in-order stream.** Processing 105's delete/execute before 104's add would silently corrupt state.

**Q: How do you recover a missing packet?**
Three escalating tiers: (1) **A/B arbitration** — the other line probably has it, so you've already recovered with no round-trip; (2) **retransmission request** over a TCP recovery channel for small recent gaps; (3) **snapshot resync** for large gaps — clear the book, apply the next full snapshot at sequence `S`, then replay buffered incrementals with `seq > S`. While recovering, mark the symbol **stale** so strategies stop quoting it.

**Q: How do you ensure all downstream consumers see the same book?**
A single authoritative builder applies events **in sequence order**, and every published update carries its source `seq`. Consumers apply the same ordered event stream, so they **converge to identical state** — this is exactly why determinism matters. For snapshot-based consumers, publish a full snapshot tagged with sequence `S`; they apply only incrementals with `seq > S`. No consumer invents ordering of its own.

**Q: How do you debug a bad book from 10:32:15 yesterday?**
This is the payoff of capture + determinism. (1) Pull the **append-only capture log** for that window — it has raw bytes, sequence numbers, and both timestamps. (2) **Replay deterministically** through the _same_ book builder used live. (3) **Diff** the replayed book against what was published, walking forward to find the **first divergent sequence number**. (4) Inspect that message: was it a gap we mishandled, a normalization bug, a cancel for an unknown order, a crossed book? Because the pipeline is deterministic and single-threaded per book, the bug reproduces exactly. You can also cross-check exchange-ts vs recv-ts to see if it was a latency/recovery event.

**Q: How would Python fit into this system?**
Python owns the **completeness-first, latency-tolerant** layers: research, backtesting, replay, validation/reconciliation, monitoring, and the control plane — using pandas/polars/pyarrow/DuckDB over the capture log. The **microsecond hot path** (NIC → arbitrate → sequence → normalize → book → publish) is C++/Rust with kernel bypass and shared-memory fan-out, because the **GIL and GC jitter** disqualify Python there. Python reads the same captured data and, via **pybind11/PyO3 bindings**, can call the _same_ book logic — keeping research and production consistent and avoiding a second, divergent implementation.

**Q: Why multicast and not TCP for the primary feed?**
Fairness and scale: the exchange sends each packet once and the network replicates it, so every subscriber gets the same bytes at nearly the same instant with no per-subscriber cost or head-of-line blocking. The price is that loss/reordering/duplication become the application's problem — handled by sequence numbers, A/B arbitration, and recovery.

**Q: Why integer prices?**
Floats break exact equality and ordering (`0.1 + 0.2 != 0.3`) and make replay non-deterministic across platforms. Fixed-point integers (price × 10^scale) are exact, comparable, and deterministic — essential for book keys and matching.

**Q: What's a crossed/locked book and what do you do?**
Crossed = best bid ≥ best ask (locked = equal). It should essentially never happen in steady state, so it signals **data loss, a normalization bug, or a missed message**. Detect it, increment an alarm metric, log the sequence and timestamps, and treat the symbol's book as suspect (mark stale / trigger resync) rather than letting strategies trade on it.

**Q: How do you handle microbursts that exceed your average throughput?**
Size for the **burst, not the mean.** Bounded ring buffers absorb short spikes; the hot path never allocates per message; slow consumers read from the durable log so they can lag without back-pressuring. If you still fall behind beyond the buffer, you **drop to snapshot resync** rather than buffering unboundedly. Monitoring on headroom and gap rate warns you before it bites.

**Q: How do you split work across symbols/cores without breaking determinism?**
Partition by symbol (or by exchange channel). Each book is mutated **single-threaded in sequence order**, so within a book there's no race; parallelism is across independent partitions only. Replay uses the same partitioning so it reproduces live exactly.

**Q: Snapshot vs incremental — how do they combine on recovery?**
Incrementals are the steady-state low-latency stream. Snapshots are periodic full books for resync. To recover: buffer live incrementals, wait for a snapshot at sequence `S`, clear+apply the snapshot, then apply buffered incrementals with `seq > S`, and resume incremental processing. The book builder must support `CLEAR` and `SNAPSHOT` event types, not just deltas.

**Q: How do you test this?**
Unit-test the **normalizer** against recorded exchange messages and the spec; unit-test the **book builder** with crafted add/cancel/execute/modify sequences including edge cases (cancel-unknown-order, price-change-modify loses priority, full execute removes order). Use **deterministic replay** of captured logs as regression/golden tests. Inject synthetic gaps and reorderings to test the sequencer and recovery state machine. Reconcile L3→L2 and against end-of-day exchange data.

---

<a name="17-signals"></a>

## 17. Things that separate a strong candidate

Drop these naturally; they're the difference between "knows the boxes" and "has built one":

- **"A wrong book is worse than a slow book"** — and the hot path therefore _fails safe_ by marking symbols stale rather than guessing.
- **Tail latency and jitter, not mean latency**, are what strategies care about — which is the real reason GC/GIL languages stay off the hot path.
- **Fixed-point integer prices**, always. Floats are a correctness _and_ determinism bug.
- **Two timestamps on every event** (exchange + receive); the delta is your core health metric and your forensic anchor.
- **A/B line arbitration recovers most loss with zero round-trip** — reach for active recovery only when passive fails.
- **Determinism = same code for live and replay**, single-threaded per book, no wall-clock branching in book logic. It's what makes "all consumers agree" and "reproduce yesterday's bug" both true.
- **Decouple hot and slow paths at the bus** — slow consumers read the durable log; they can never back-pressure trading.
- **Cancel/execute for an unknown order_id is a gap signal**, not something to silently ignore.
- **Design for the microburst**, not the average; bound your buffers and fall back to snapshot resync.
- **Be honest about Python:** it owns research/replay/validation/monitoring; the µs path is C++/Rust, and bindings keep the two consistent.

---

### Quick verbal walkthrough (your 60-second close)

> "Exchange data comes in over redundant multicast lines. I arbitrate A/B to dedupe and recover single-line loss for free, then sequence into a strictly in-order, gap-checked stream — buffering reorders briefly and escalating to retransmit or snapshot resync when a gap won't fill, marking the symbol stale meanwhile. A per-venue normalizer turns wire messages into one internal event with fixed-point prices and exchange+receive timestamps. A single-threaded-per-symbol builder maintains L3 books, aggregating to L2, and alarms on crossed books. I fan out on two paths: a bounded, conflatable, allocation-free ring for latency-sensitive strategies that fails safe under stress, and a durable append-only log for research, backtest, monitoring, and compliance. Everything is deterministically replayable through the same code, so all consumers agree and I can reproduce any historical book to the message. The hot µs path is C++/Rust with kernel bypass; Python owns replay, validation, analytics, and monitoring, sharing the same logic through bindings."

---

_Built for interview prep. Adapt the depth per interviewer: hardware/networking folks want the multicast/kernel-bypass/jitter story; quant-dev folks want the book LLD, determinism, and the Python boundary; HLD-focused rounds want the recovery state machine and the hot/slow path split._
