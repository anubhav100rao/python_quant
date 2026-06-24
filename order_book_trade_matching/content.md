# Limit Order Book & Matching Engine — Interview Study Guide

> Scope: LLD (classes, data structures, algorithms) **and** HLD (sharding, persistence, recovery, determinism). Python-first, with C++ optimizations called out where they matter. All Python in this guide is tested and runnable.

---

## 0. The 60-second whiteboard pitch

If an interviewer says _"design an order book / matching engine,"_ open with this and then go deep where they push:

> "A matching engine maintains, **per symbol**, two sorted books — bids and asks. Incoming orders match against the opposite side by **price-time priority**: best price first, FIFO within a price. I keep three structures: a sorted map of `price → price-level` for each side (log P), an intrusive **doubly linked list** per price level for O(1) FIFO insert/remove, and a hash map `order_id → order node` for O(1) cancel/modify lookup. The match loop is **single-threaded and deterministic per symbol**; I parallelize _across_ symbols, never inside one book. For durability I **journal input commands before applying them** (event sourcing); recovery is snapshot + replay. Because the engine is deterministic, replay reproduces identical trades, and every execution report carries a monotonic id so downstream is idempotent."

Everything below expands each clause of that paragraph.

---

## 1. Problem framing & requirements

**Functional**

- Accept `add` (limit/market/IOC/FOK), `cancel`, `modify`.
- Maintain bid book and ask book with price-time priority.
- Match crossing orders, produce trades (fills), support **partial fills**.
- Emit **execution reports** (acks, fills, cancels, rejects).
- Provide market-data view (top-of-book and L2 depth).

**Non-functional (this is where trading firms probe)**

- **Determinism**: same input sequence ⇒ identical output, every replay.
- **Low latency**: tail latency (p99/p999) matters more than mean.
- **Throughput**: millions of messages/sec aggregate across symbols.
- **Durability / recoverability**: survive process and machine crashes.
- **Correctness invariants**: no negative quantities, books never cross after a match completes, no duplicate fills, conserved quantity (Σ fills = Σ matched).

**Clarifying questions to ask the interviewer** (shows seniority):

1. Single symbol or multi-symbol? (decides whether sharding is in scope)
2. Which order types and time-in-force? (limit only vs full matrix)
3. Price-time (FIFO) or pro-rata allocation? (futures markets often pro-rata)
4. Is self-trade prevention (STP) required?
5. Do we need exact exchange semantics for `modify` priority?
6. Latency target — microseconds (HFT venue) or milliseconds (crypto/retail)?
7. Durability requirement — disk fsync vs in-memory replication?

---

## 2. Domain vocabulary

| Term                    | Meaning                                                                        |
| ----------------------- | ------------------------------------------------------------------------------ |
| **Bid / Ask**           | Buy orders (bids) and sell orders (asks).                                      |
| **Best bid / best ask** | Highest buy price / lowest sell price = **top of book**.                       |
| **Spread**              | best_ask − best_bid.                                                           |
| **Crossing**            | A new order whose price overlaps the opposite side ⇒ it matches.               |
| **Maker**               | The resting order that provides liquidity.                                     |
| **Taker**               | The incoming aggressing order that removes liquidity.                          |
| **Partial fill**        | Order filled for less than its full quantity; remainder stays/cancels.         |
| **Price-time priority** | Match best price first; within a price, oldest order first (FIFO).             |
| **Pro-rata**            | Alternative: split a fill across resting orders proportional to size.          |
| **Level / depth**       | All resting quantity at one price (L2 = aggregated per price; L3 = per order). |
| **TIF**                 | Time-in-force: GTC, DAY, IOC, FOK, etc.                                        |
| **Execution report**    | The acknowledgement/fill/cancel/reject message stream back to clients.         |

**Price-time vs pro-rata** — a common follow-up:

- **Price-time (FIFO)**: rewards being early; simpler; dominant in equities. Encourages latency competition.
- **Pro-rata**: rewards posting size; common in some interest-rate/FX futures (e.g., certain CME products). Reduces the value of being microseconds faster, so it changes participant behavior. Often combined with a small "top-of-book" or "FIFO priority" portion.

Default to **price-time** unless told otherwise, but mention you know pro-rata exists and why a venue would pick it.

---

## 3. The matching rule (precise)

```
Incoming BUY  at price P matches while  best_ask <= P   (and quantity remains)
Incoming SELL at price P matches while  best_bid >= P   (and quantity remains)
MARKET order  matches while opposite side is non-empty  (price ignored)
```

Within a crossing price level, fill orders **in FIFO order** (oldest first). A trade executes at the **resting (maker) price**, not the taker's limit price — the taker may get **price improvement**. (E.g., a buy limit at 102 hitting a resting ask at 101 trades at 101.)

After matching, the leftover of the incoming order:

- **LIMIT** ⇒ rests on the book at its limit price.
- **MARKET / IOC** ⇒ cancelled (never rests).
- **FOK** ⇒ the whole order is killed up front unless fully fillable.

---

## 4. Low-Level Design

### 4.1 Operations & target complexity

| Operation                       | Target       | Why achievable                                                         |
| ------------------------------- | ------------ | ---------------------------------------------------------------------- |
| Add (resting)                   | **O(log P)** | locate/create price level in a sorted map (P = distinct prices)        |
| Add (matching)                  | O(F)         | F = number of resting orders consumed                                  |
| Cancel                          | **O(1)**     | hash lookup + unlink intrusive node (+ O(log P) only if level empties) |
| Modify (down-size, same price)  | **O(1)**     | mutate quantity in place, keep queue position                          |
| Modify (price change / size-up) | O(log P)     | cancel + re-add (loses priority)                                       |
| Best bid / best ask             | **O(1)**     | peek min/max of the sorted map                                         |

> Key insight interviewers want: **O(1) cancel** is the reason for the `order_id → node` hash map plus an **intrusive doubly linked list**. A plain `deque`/array can't remove an arbitrary element in O(1).

### 4.2 Data structure selection (the core decision)

Three coupled choices:

**(a) Price levels per side**

| Option                                                                    | Best px                 | Insert   | Notes                                                                       |
| ------------------------------------------------------------------------- | ----------------------- | -------- | --------------------------------------------------------------------------- |
| **Balanced BST / sorted map** (`std::map`, `sortedcontainers.SortedDict`) | O(1) peek / O(log P)    | O(log P) | General, unbounded price range. **Default answer.**                         |
| **Binary heap**                                                           | O(1) top / O(log P) pop | O(log P) | ✗ Bad: can't cancel arbitrary order, no ordered iteration for depth. Avoid. |
| **Array indexed by price tick**                                           | O(1)                    | O(1)     | ✓ Fastest. Requires bounded, known tick range. The HFT choice (see §6).     |

**(b) Order queue within a price level**

- **Intrusive doubly linked list** (node carries `prev/next`): O(1) append (time priority) and O(1) unlink (cancel). Winner.
- `collections.deque`: O(1) ends but **O(n) arbitrary removal** ⇒ bad for cancel.
- In Python, `OrderedDict[order_id → order]` is a clean alternative: O(1) FIFO append _and_ O(1) removal by key. (I use an explicit linked list below to mirror the C++ design, but mention `OrderedDict` as the Pythonic shortcut.)

**(c) Order lookup**

- `dict[order_id → Order]` (hash map). The `Order` holds a pointer to its node/level so cancel is O(1).

So the canonical layout:

```
OrderBook
├── bids: SortedDict[price -> PriceLevel]      # max price = best
├── asks: SortedDict[price -> PriceLevel]      # min price = best
└── orders: dict[order_id -> Order]            # O(1) cancel/modify

PriceLevel (one price)
└── intrusive doubly linked list of Orders  (head=oldest ... tail=newest)

Order
└── prev, next (siblings in its level), level (back-pointer)
```

### 4.3 Reference Python implementation

Tested and passing (basic match, price-time priority, O(1) cancel, modify semantics, market, IOC, FOK, determinism).

```python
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


class Order:
    """Intrusive node: prev/next link it into its PriceLevel's FIFO list."""
    __slots__ = ("order_id", "side", "price", "quantity", "seq",
                 "prev", "next", "level")

    def __init__(self, order_id, side, price, quantity, seq):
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

    def __init__(self, price):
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
        self.bids: SortedDict[int, PriceLevel] = SortedDict()  # max=best -> peekitem(-1)
        self.asks: SortedDict[int, PriceLevel] = SortedDict()  # min=best -> peekitem(0)
        self.orders: dict[int, Order] = {}
        self._seq = 0
        self._trade_seq = 0

    def _next_seq(self):       self._seq += 1;       return self._seq
    def _next_trade_seq(self): self._trade_seq += 1; return self._trade_seq

    def best_bid(self): return self.bids.peekitem(-1)[0] if self.bids else None
    def best_ask(self): return self.asks.peekitem(0)[0] if self.asks else None

    # ---- public API ----
    def submit(self, order_id, side, price, quantity,
               order_type=OrderType.LIMIT) -> List[Trade]:
        assert quantity > 0
        order = Order(order_id, side, price, quantity, self._next_seq())

        if order_type == OrderType.FOK and not self._can_fully_fill(side, price, quantity):
            return []  # killed; book untouched

        trades = self._match(order, order_type)

        if order.quantity > 0 and order_type == OrderType.LIMIT:
            self._rest(order)          # MARKET/IOC/FOK remainder never rests
        return trades

    def cancel(self, order_id) -> bool:
        order = self.orders.pop(order_id, None)
        if order is None:
            return False
        level = order.level
        level.unlink(order)
        if level.is_empty():
            (self.bids if order.side == Side.BUY else self.asks).__delitem__(level.price)
        return True

    def modify(self, order_id, new_price, new_quantity) -> List[Trade]:
        old = self.orders.get(order_id)
        if old is None:
            return []
        # Keep time priority ONLY on a same-price quantity *decrease*.
        if new_price == old.price and 0 < new_quantity < old.quantity:
            old.level.total_qty -= (old.quantity - new_quantity)
            old.quantity = new_quantity
            return []
        side = old.side
        self.cancel(order_id)          # price change / size-up => lose priority, re-cross
        if new_quantity <= 0:
            return []
        return self.submit(order_id, side, new_price, new_quantity, OrderType.LIMIT)

    # ---- matching ----
    def _opposite(self, side): return self.asks if side == Side.BUY else self.bids

    def _crosses(self, side, price, otype, best):
        if best is None:        return False
        if otype == OrderType.MARKET: return True
        return best <= price if side == Side.BUY else best >= price

    def _match(self, order, otype) -> List[Trade]:
        trades, opp = [], self._opposite(order.side)
        while order.quantity > 0 and opp:
            best_price = opp.peekitem(0)[0] if order.side == Side.BUY else opp.peekitem(-1)[0]
            if not self._crosses(order.side, order.price, otype, best_price):
                break
            level = opp[best_price]
            while order.quantity > 0 and level.head is not None:
                maker = level.head
                fill = min(order.quantity, maker.quantity)
                trades.append(Trade(self._next_trade_seq(), self.symbol, maker.price,
                                    fill, order.order_id, maker.order_id, order.side))
                order.quantity -= fill
                maker.quantity -= fill
                level.total_qty -= fill
                if maker.quantity == 0:
                    level.unlink(maker)
                    del self.orders[maker.order_id]
            if level.is_empty():
                del opp[best_price]
        return trades

    def _can_fully_fill(self, side, price, quantity) -> bool:
        opp, need = self._opposite(side), quantity
        items = iter(opp.items()) if side == Side.BUY else iter(reversed(opp.items()))
        for lvl_price, level in items:
            crosses = lvl_price <= price if side == Side.BUY else lvl_price >= price
            if not crosses:
                break
            need -= level.total_qty
            if need <= 0:
                return True
        return need <= 0

    def _rest(self, order):
        book = self.bids if order.side == Side.BUY else self.asks
        level = book.get(order.price)
        if level is None:
            level = PriceLevel(order.price)
            book[order.price] = level
        level.append(order)
        self.orders[order.order_id] = order
```

### 4.4 Walkthroughs

**Partial fill + price improvement**

```
Resting asks:  101 × 10  (maker A),  102 × 5 (maker B)
Incoming:      BUY 102 × 12
→ fill 10 @ 101 (taker improved from its 102 limit), A removed
→ fill  2 @ 102, B now has 3 left and KEEPS priority (front of its level)
→ taker fully filled, does not rest
Result: best_ask = 102 (qty 3), no bid
```

**Price-time priority (FIFO)**

```
Resting bids @100:  order#1 × 5 (older),  order#2 × 5 (newer)
Incoming SELL 100 × 6
→ fill 5 from #1 (oldest first), #1 removed
→ fill 1 from #2, #2 has 4 left
```

**O(1) cancel** — `orders[id]` gives the node directly; `level.unlink(node)` splices it out with no scan.

### 4.5 Order types & time-in-force

| Type                  | Behavior                                                   | Rests?          |
| --------------------- | ---------------------------------------------------------- | --------------- |
| **LIMIT**             | Match up to limit price, remainder rests.                  | Yes (remainder) |
| **MARKET**            | Match at any price until filled or book empty.             | No              |
| **IOC**               | Match what's available now, cancel remainder.              | No              |
| **FOK**               | Fill entirely immediately or kill the whole order.         | No              |
| **Post-only**         | Reject (or reprice) if it would cross — guarantees maker.  | Yes             |
| **Stop / stop-limit** | Held _off-book_ until trigger price prints, then injected. | After trigger   |

TIF: **GTC** (rest until cancelled), **DAY** (expire at session end), **GTD** (good-till-date), **IOC/FOK** (above). Stops and DAY/GTD expiries are typically handled _outside_ the core match loop (a separate trigger/expiry service injects/cancels), to keep the hot path branch-free.

### 4.6 Modify semantics & priority (high-value detail)

Real exchanges modify = **cancel + add**, with one important exception:

- **Quantity decrease, same price** → keep queue position (you didn't take more from anyone, so you keep your spot). O(1) in-place.
- **Price change** → always lose time priority (go to back of the new level) and possibly cross immediately.
- **Quantity increase** → lose priority (back of queue) — otherwise you'd jump the line by upsizing.

Stating these three rules unprompted signals you've thought about real venue behavior. (Some venues let you _amend down_ without losing priority; almost none let you keep priority on a size-up.)

### 4.7 Execution reports

Every command produces an ordered, traceable report stream:

- `ACK` (accepted, resting) / `REJECT` (with reason).
- `FILL` / `PARTIAL_FILL` (price, qty, maker/taker ids, cumulative qty, leaves qty).
- `CANCELED` / `REPLACED`.
- `TRADE` carries a **monotonic `seq`** → this is the dedup key that makes downstream idempotent (§7.7).

---

## 5. Tradeoffs (deep)

| Decision              | Option A             | Option B                               | Pick / when                                                             |
| --------------------- | -------------------- | -------------------------------------- | ----------------------------------------------------------------------- |
| Price-level container | Sorted map (log P)   | Array by tick (O(1))                   | Array when tick range is bounded & latency-critical; map for generality |
| Level queue           | Linked list          | `deque`/array                          | Linked list — need O(1) arbitrary removal                               |
| Order lookup          | Hash map             | Tree                                   | Hash map (O(1)); dense array if ids are dense                           |
| Allocation            | malloc per order     | Object pool / arena                    | Pool in hot path — kills GC/malloc jitter                               |
| Threading             | Single-thread/symbol | Multi-thread/book                      | **Single** per symbol; parallelize across symbols                       |
| Modify                | In-place down-size   | Always cancel+add                      | In-place only for same-price decrease                                   |
| Durability            | fsync to disk        | In-memory replication (Raft/Aeron)     | Replication for µs-class venues; fsync acceptable for ms-class          |
| Persistence content   | Final state only     | **Input events**                       | Persist _inputs_ (event sourcing) — replayable, auditable               |
| Market data           | Snapshot each tick   | Incremental deltas + periodic snapshot | Deltas + snapshots; full snapshot per tick is too heavy                 |
| Price representation  | float                | **integer ticks**                      | Always integers — determinism + no FP error                             |

**Why single-threaded wins inside a book:** the book is a tiny, hot, mutable shared structure. Locking it serializes everything anyway, and lock/CAS contention adds tail latency and _non-determinism_ (thread scheduling). A single thread on a pinned core with no locks is both faster (no synchronization, cache-resident) and deterministic. You scale by running many such single-threaded engines, one per symbol/partition.

---

## 6. C++ / performance optimization

Python is for **correctness and prototyping**. The interpreter, the GIL, per-object boxing, and GC pauses make it unsuitable for a µs-latency engine. The hot path gets rewritten in C++/Rust. What changes:

**1. Integer prices (ticks), never floats.** `price = round((quoted − floor) / tick_size)`. Avoids FP nondeterminism and enables array indexing.

**2. Array-of-levels indexed by tick instead of `std::map`.** Price range is bounded and known. Index directly → O(1), branch-light, cache-friendly. Track `best_bid_idx` / `best_ask_idx` and walk the array when a level empties.

```cpp
struct Level { uint64_t total_qty; Order* head; Order* tail; };
std::array<Level, NUM_TICKS> bids, asks;   // direct index by tick
int best_bid_idx, best_ask_idx;            // maintained incrementally
```

Tradeoff: memory ∝ price range; sparse far-from-touch ticks waste space. Hybrid: dense array near the touch, map for the tail.

**3. Intrusive linked lists — no per-node allocation.** The `next/prev` live _inside_ the `Order` struct; the order is already allocated, so linking costs zero allocation.

**4. Object pool / arena for orders.** Pre-allocate a slab; `acquire()`/`release()` from a free list. No `malloc`/`free` in the hot path ⇒ no allocator jitter, no fragmentation.

```cpp
template <class T, size_t N> struct Pool {
    alignas(64) std::array<T, N> slab;
    std::vector<T*> free_list;
    T* acquire() { T* p = free_list.back(); free_list.pop_back(); return p; }
    void release(T* p) { free_list.push_back(p); }
};
```

**5. Replace `std::unordered_map` for order lookup.** It chains nodes (cache-hostile). Use an open-addressing map (e.g. `absl::flat_hash_map`) or, if `order_id`s are dense/assignable, a plain array `Order* by_id[N]`.

**6. Cache & layout.** Keep the hot fields (`price`, `qty`, `next`) together and small. Consider **SoA** for level scans. `alignas(64)` hot structs and pad to avoid **false sharing** across cores.

**7. Branch & call discipline.** `[[likely]]`/`[[unlikely]]` (or `__builtin_expect`) on the common path; aggressive `inline`; avoid virtual dispatch in the match loop (no polymorphism / CRTP instead).

**8. Inter-thread handoff = lock-free SPSC ring buffer (LMAX Disruptor style).** Gateway→sequencer→engine→publisher hops use single-producer/single-consumer ring buffers, not mutex queues. Pre-sized, no allocation, mechanical-sympathy friendly.

**9. Busy-poll, don't block.** Spin on the ring buffer instead of condition variables — trades CPU for the elimination of wakeup latency (~µs). Pin/`isolcpus` the engine thread, disable frequency scaling, be NUMA-local.

**10. Keep I/O off the hot path.** Journaling, logging, and market-data serialization go through a ring buffer to _other_ threads/cores. The match thread does memory ops only.

**11. System-level.** Huge pages (fewer TLB misses), kernel-bypass NICs (DPDK / Solarflare / `io_uring`) for ingress/egress, CPU isolation, `mlock` to avoid page faults.

**What stays the same as the Python design:** the _algorithm_ and _invariants_ are identical. The Python version is a faithful executable spec; C++ changes the _representation_ (array vs map, pool vs GC, ring buffer vs queue) to remove allocation, indirection, and cache misses.

> If asked "could you make the Python fast enough?": `__slots__`, avoiding attribute churn, `array`/buffer types, PyPy, or a Cython/C-extension hot core help — but you'll still pay the GIL and GC. For real venues the answer is a native core with Python only at the edges (config, tooling, tests).

---

## 7. High-Level / System Design

### 7.1 Architecture

```
   clients          ┌──────────────┐
 (FIX / binary) ───▶│   Gateways   │  auth, risk/credit pre-checks, rate limit,
                    │ (stateless)  │  normalize to internal command format
                    └──────┬───────┘
                           │ commands
                           ▼
                    ┌──────────────┐   assigns GLOBAL monotonic seq,
                    │  Sequencer   │   journals BEFORE fan-out,
                    │ (single wtr) │   total order per partition
                    └──────┬───────┘
                           │ ordered, journaled command stream
        ┌──────────────────┼───────────────────┐
        ▼                  ▼                    ▼
   ┌─────────┐        ┌─────────┐          ┌─────────┐
   │ Shard A │        │ Shard B │          │ Shard C │   matching engines:
   │ AAPL…   │        │ MSFT…   │          │ TSLA…   │   single-thread / symbol set
   └────┬────┘        └────┬────┘          └────┬────┘
        │ exec reports + book deltas             │
        ▼                  ▼                    ▼
                    ┌──────────────┐
                    │  Publishers  │  L2/L3 market data, drop-copy,
                    │              │  fills → OMS / risk / clearing
                    └──────────────┘
```

### 7.2 Sequencer + event sourcing (the backbone)

A **single sequencer** assigns a global, monotonically increasing `seq` to every command and **writes it to a durable journal before any engine processes it**. This gives:

- A **total order** of events (the source of truth).
- **Determinism**: engines are pure functions of the ordered event stream.
- **Auditability/replay**: the journal _is_ the system's history.

> Persist **input events, not final state.** Final state is a derived view you can always rebuild; inputs are irreplaceable. This is the single most important HLD point for this problem.

### 7.3 Sharding by symbol

- **Route** each symbol to exactly one partition: `partition = hash(symbol) % N`, or a directory/config map for hot symbols.
- Each partition owns a disjoint set of symbols and runs a **single-threaded** engine. Books never share state ⇒ embarrassingly parallel across symbols, zero cross-partition locking.
- **Hot-symbol handling**: a few symbols dominate volume. Give them dedicated cores/partitions; co-locate cold symbols. Rebalance by moving a symbol = quiesce → snapshot → ship state → resume on new partition (sequence continuity preserved).
- **Cross-symbol orders** (spreads, baskets, implied/synthetic matching) break the clean partition and are the hard part — usually handled by a dedicated "implied" engine or by routing the multi-leg order to a coordinator. Call this out as a known complication; don't pretend per-symbol sharding solves it.

### 7.4 Persistence & durability

- **Write-ahead log (WAL)**: append command, make it durable, _then_ apply. Durability options, by latency:
    - **fsync to disk** per message — simplest, ~ms; or **group commit** (batch fsync) to amortize.
    - **In-memory replication** to N replicas (Raft / Aeron / custom) — ack when a quorum has it in memory. µs-class venues prefer this; disk is async/off-path.
- **Snapshots**: periodically serialize full book state + `last_applied_seq`. Bounds replay time. Take via copy-on-write or a brief quiesce so you don't stall matching.

### 7.5 Recovery / replay

```
recover():
    load latest snapshot  -> state, applied_seq
    for cmd in journal where cmd.seq > applied_seq:
        apply(cmd)        # deterministic engine reproduces exact trades
```

Because matching is deterministic, replay regenerates the **identical** trade stream (same trade `seq`s). Downstream consumers that already saw some of those trades simply **dedup by `seq`** — no double-processing.

Verified end-to-end (live run vs fresh engine replaying the journal produced identical book state and trades):

```
live trades   : [(1, 101, 4, 3, 1), (2, 101, 6, 4, 1)]
live state    : {'bids': [(101, 2)], 'asks': []}
recovered     : {'bids': [(101, 2)], 'asks': []}   ← matches
```

### 7.6 Determinism — what breaks it (and the fixes)

| Source of nondeterminism                       | Fix                                                                              |
| ---------------------------------------------- | -------------------------------------------------------------------------------- |
| Wall-clock time in logic                       | Use the sequencer's logical seq / journaled timestamp, never `now()` in matching |
| Floating-point prices                          | Integer ticks                                                                    |
| Hash-map iteration order                       | Never iterate a hash map for matching; order by price/seq only                   |
| Multi-threading the book                       | Single writer per partition                                                      |
| Random tie-breaks                              | Tie-break deterministically (price, then arrival seq)                            |
| Non-deterministic inputs (RNG, external calls) | Capture results as events in the journal                                         |

### 7.7 Idempotency & no duplicate fills

Three layers:

1. **Deterministic engine** ⇒ replay yields identical trades with identical `seq`s.
2. **Every execution report carries a unique, monotonic id** (e.g., the trade `seq`, or `(partition, seq)`).
3. **Idempotent consumers**: OMS/risk/clearing dedup by that id (upsert keyed on `seq`). So even if a report is delivered twice (retry, replay, failover), the _effect_ happens once.

This is **exactly-once _effect_, not exactly-once _delivery_** — you get at-least-once delivery + idempotent application. Inbound, dedup client requests by `(client_id, client_order_id)` so a resend doesn't create two orders.

### 7.8 HA / failover

- **State-machine replication / primary-backup**: a hot standby consumes the _same_ ordered event stream and stays in lock-step. On primary failure, the standby (already at the latest applied `seq`) takes over; clients reconnect to a gateway that points at the new primary.
- **Sequence continuity**: the new primary continues from the last journaled `seq`; no gaps, no dupes (downstream dedups any overlap).
- Health-check/leader election (e.g., via the same consensus layer used for the journal).

### 7.9 Market data dissemination

- **L2 (aggregated per price)** and **L3 (per order)** feeds as **incremental deltas** plus a **periodic full snapshot** (so late joiners can sync: snapshot + apply deltas with seq ≥ snapshot seq).
- Publishing is **off the hot path** (ring buffer → publisher cores). Conflation for slow consumers; never conflate the journal.
- Each delta carries the engine `seq` so consumers detect gaps and request a resync.

---

## 8. Latency: bottlenecks & budget

Order, roughly, of what hurts tail latency — and the fix:

| Bottleneck                                                           | Fix                                                                       |
| -------------------------------------------------------------------- | ------------------------------------------------------------------------- |
| **Memory allocation** in hot path (malloc / Python GC)               | Object pools, arenas; no allocation per order                             |
| **Cache misses** (pointer chasing, `unordered_map`, scattered nodes) | Array-by-tick, SoA, intrusive lists, flat hash maps, prefetch             |
| **Lock contention / CAS**                                            | Single-threaded per book; lock-free SPSC ring buffers between stages      |
| **Syscalls / logging / I/O on path**                                 | Move journaling, logging, MD serialization to other cores via ring buffer |
| **GC pauses** (managed langs)                                        | Native core; if managed, zero-allocation steady state                     |
| **Branch mispredicts**                                               | Branch hints, sort hot path, keep market/stop logic out of the core loop  |
| **Thread wakeups** (condvars)                                        | Busy-poll on pinned, isolated cores                                       |
| **Network ingress/egress & serialization**                           | Kernel bypass (DPDK/Solarflare), compact binary protocol, batching        |
| **Cross-NUMA / false sharing**                                       | NUMA-local data, `alignas(64)` padding                                    |

**Mean is a lie; optimize p99/p999.** A jitter spike (a GC pause, a page fault, a cache-cold map) is what gets you picked off. The whole design — single thread, no allocation, no locks, no syscalls on the path, kernel bypass — is in service of flat tails.

---

## 9. Likely follow-ups (answered)

**How do you shard by symbol?**
`partition = hash(symbol) % N` (or a config/directory for hot names). One partition = disjoint symbol set, single-threaded engine, no shared state ⇒ parallel across symbols. Rebalance hot symbols by quiesce → snapshot → migrate → resume with sequence continuity. Cross-symbol/spread orders need a dedicated coordinator/implied engine.

**How do you recover after a crash?**
Event sourcing: journal every input command (durably, before applying). Recovery = load latest snapshot + replay journal tail (`seq > applied_seq`). Deterministic engine reproduces identical trades; downstream dedups by `seq`.

**How do you guarantee no duplicate fills?**
Determinism + monotonic trade ids + idempotent consumers (upsert by `seq`). At-least-once delivery, exactly-once _effect_. Dedup inbound by `(client_id, client_order_id)`.

**How do you handle modify as cancel + add?**
Default cancel+re-add (loses priority, may re-cross). Exception: **same-price quantity decrease keeps queue position** (O(1) in place). Price change or size-up always loses priority — otherwise you'd jump the FIFO queue.

**How do you handle market orders?**
Match while the opposite side is non-empty, ignoring price; remainder never rests (cancelled). Add protections in practice: price bands / max slippage / "market-to-limit" so a thin book can't fill at absurd prices.

**What is the latency bottleneck?**
Allocation and cache misses first, then any lock/syscall/log on the path. Fixed by pools, array-by-tick + intrusive lists, single-threaded lock-free design, off-path I/O, kernel bypass. Optimize tail (p99/p999), not mean.

**Bonus ones to be ready for:**

- _Self-trade prevention?_ Tag orders with participant id; on a would-be self-match, cancel-newest / cancel-oldest / decrement per policy before emitting a trade.
- _How are stops handled?_ Off-book trigger service watches the last trade / book; on trigger, injects a market/limit order into the stream (as a normal sequenced command) — keeps the core loop branch-free.
- _Pro-rata allocation?_ Allocate a fill across resting orders proportional to size (often with a min lot and a FIFO/top priority slice). Changes incentives away from pure speed.
- _Why not multithread one book?_ Locking serializes it anyway and adds nondeterminism + tail latency; a pinned single thread is faster and reproducible.
- _Conservation invariant?_ Σ(taker filled) = Σ(maker filled) every match; assert in tests.

---

## 10. Interview question bank

**LLD / coding**

1. Implement `add/cancel/match` with price-time priority. (the §4.3 code)
2. Make `cancel` O(1). (hash map → intrusive node → unlink)
3. Support partial fills and price improvement.
4. Add IOC, FOK, market; define resting rules for each.
5. Implement `modify` with correct priority semantics.
6. Return L2 depth (top N levels) efficiently.
7. Add self-trade prevention.
8. Prove the conservation invariant in a test.

**HLD / system design** 9. Multi-symbol engine: how do you shard and scale? 10. Make it crash-recoverable. (event sourcing + snapshot + replay) 11. Guarantee no duplicate fills across failover. 12. Design the market-data feed (L2/L3, snapshot+delta, resync). 13. Where's the durability/latency tradeoff (fsync vs replication)? 14. How do you keep it deterministic? Enumerate what breaks determinism. 15. Hot-symbol skew: how do you load-balance partitions?

**Reasoning / tradeoffs** 16. Why single-threaded per book instead of a concurrent data structure? 17. Sorted map vs array-by-tick vs heap for price levels — when each? 18. Why persist input events instead of final state? 19. What's your p99 latency budget and where does it go? 20. Float vs integer prices — why does it matter beyond rounding?

**Behavioral hooks (STAR-ready, given your background)**

- A determinism/replay bug you debugged in an exchange/matching context.
- A latency optimization with a measured before/after (allocation/cache/lock).
- A trade-reporting / idempotency design decision and its failure modes.

---

## 11. Cheat sheet / TL;DR

- **Structures:** `SortedDict[price→level]` per side (log P) · intrusive **DLL** per level (O(1) FIFO + unlink) · `dict[id→order]` (O(1) cancel).
- **Match rule:** buy while `best_ask ≤ price`; sell while `best_bid ≥ price`; trade at **maker** price; FIFO within a level.
- **Resting:** LIMIT remainder rests; MARKET/IOC/FOK remainder cancels; FOK kills up front if not fully fillable.
- **Modify:** cancel+add, _except_ same-price down-size keeps priority.
- **Threading:** single-thread + deterministic **per symbol**; parallelize **across** symbols.
- **Persistence:** journal **input events** before applying; snapshot to bound replay.
- **Recovery:** snapshot + replay tail; deterministic ⇒ identical trades.
- **No dup fills:** monotonic trade `seq` + idempotent consumers (exactly-once _effect_).
- **C++ wins:** integer ticks · array-by-tick · object pools · intrusive lists · flat hash map · SPSC ring buffers · busy-poll on pinned isolated cores · I/O off the hot path · kernel bypass.
- **Optimize p99/p999, not mean.**

```

*Files alongside this guide:* `order_book.py` (engine), `test_order_book.py` (10 passing tests), `engine_replay.py` (WAL + recovery demo).
```
