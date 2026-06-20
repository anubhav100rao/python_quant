# IMC Quantitative Python Developer Interview Cheat Sheet

## Goal of the 2-Hour Station

This interview is likely not about solving a pure LeetCode problem quickly.

It is more about:

```text
clarifying requirements
choosing the right data structures
explaining tradeoffs
coding clean Python
handling edge cases
testing incrementally
reasoning about real-world trading/research systems
```

The interviewer wants to observe **how you think**, not only whether you reach the final answer.

---

# Universal Interview Framework

For every problem, follow this structure:

```text
1. Clarify requirements
2. Ask about input size and operation frequency
3. Identify source of truth
4. Start with brute force
5. Explain why brute force may be slow
6. Choose data structures based on operations
7. State invariants
8. Code a simple working version
9. Test edge cases
10. Discuss follow-ups and scaling
```

Useful phrase:

```text
The right data structure depends on the operation mix.
If updates are frequent, I need efficient mutation.
If queries are frequent, I need an index.
If both are frequent, I may need multiple data structures with one source of truth.
```

---

# Core Data Structure Mapping in Python

| Concept                | Python Tool                  | Must Remember                                              |
| ---------------------- | ---------------------------- | ---------------------------------------------------------- |
| Dynamic Array          | `list`                       | O(1) append/pop at end, O(n) insert/delete at front/middle |
| Queue / Sliding Window | `collections.deque`          | O(1) append/pop from both ends                             |
| Hash Table             | `dict`, `set`                | Average O(1) lookup/update/delete                          |
| Frequency Map          | `defaultdict`, `Counter`     | Useful for counts, grouping, aggregation                   |
| Heap                   | `heapq`                      | Min-heap only; use negative values for max-heap            |
| Ordered Search         | `bisect` on sorted list      | Search O(log n), insert/delete O(n)                        |
| Linked List            | custom nodes / `OrderedDict` | Useful for LRU-style O(1) remove/move                      |
| BST / Ordered Map      | not built-in                 | Discuss balanced BST / sorted container conceptually       |

---

# Must-Know Python Complexity Points

```text
list.append(x)       -> amortized O(1)
list.pop()           -> O(1)
list.pop(0)          -> O(n), avoid for queue
x in list            -> O(n)
x in set/dict        -> average O(1)
deque.append         -> O(1)
deque.popleft        -> O(1)
heapq.heappush       -> O(log n)
heapq.heappop        -> O(log n)
bisect_left          -> O(log n)
insort               -> O(n), because list shifts elements
```

Important interview sentence:

```text
Python does not have a built-in balanced BST. If I need frequent ordered insert/delete/rank/range queries, I would discuss using a balanced BST or sorted container. If update volume is moderate, a sorted list plus bisect may be acceptable.
```

---

# Core Design Principle

## Source of Truth + Indexes

Many real-world systems use one structure as the **source of truth** and other structures as **indexes**.

Example:

```text
dict: order_id -> current order state        # source of truth
heap: best bid / best ask index              # may contain stale data
deque: FIFO order at same price              # ordering index
```

Must say:

```text
The dictionary is the source of truth. The heap may contain stale entries. Before returning the top, I clean stale heap entries.
```

This is extremely important for IMC-style problems.

---

# Pattern 1: Heap + Hash Map + Lazy Deletion

## Problems Covered

```text
Order book best bid/ask
Task scheduler
TTL cache
Expiring orders
Top K active symbols
Median with deletions
Market data venue quote aggregation
Priority queue with cancel/modify
```

## Crux

A heap is great for repeatedly getting min/max, but it does not support efficient arbitrary deletion or modification.

## Must Talk About

```text
heap gives O(log n) insert and pop
dict gives O(1) lookup by id
cancel/modify in heap is hard
use lazy deletion
dict is source of truth
heap may contain stale entries
clean stale entries before answering query
```

## Template

```python
import heapq

class LazyHeap:
    def __init__(self):
        self.heap = []
        self.active = {}

    def add(self, item_id, priority):
        self.active[item_id] = priority
        heapq.heappush(self.heap, (priority, item_id))

    def cancel(self, item_id):
        if item_id in self.active:
            del self.active[item_id]

    def _clean(self):
        while self.heap:
            priority, item_id = self.heap[0]
            if item_id not in self.active:
                heapq.heappop(self.heap)
            elif self.active[item_id] != priority:
                heapq.heappop(self.heap)
            else:
                break

    def top(self):
        self._clean()
        if not self.heap:
            return None
        return self.heap[0]
```

## Complexity

```text
add        -> O(log n)
cancel     -> O(1) average
modify     -> O(log n), insert new heap entry
top        -> amortized O(log n) because stale entries are eventually removed once
```

## Common Follow-Ups

```text
What if too many stale entries accumulate?
How would you periodically rebuild the heap?
What if worst-case latency matters?
What if arbitrary deletion must be guaranteed O(log n)?
```

Strong answer:

```text
If stale heap entries become too many, I can rebuild the heap from the active dictionary when heap size exceeds, say, 2x active size.
```

---

# Pattern 2: Sliding Window with Deque

## Problems Covered

```text
Rate limiter
Rolling VWAP
Rolling moving average
Rolling volatility
Recent trades
Recent logs
Windowed market-data statistics
Request counter
Data quality checks over recent events
```

## Crux

Maintain only events inside the active time/count window.

## Must Talk About

```text
deque stores events in arrival/time order
append new event at right
remove expired events from left
maintain running sums/counts for O(1) query
```

## Exact Sliding Window Log Rate Limiter

Problem:

```text
Allow at most K requests per user in last T seconds.
```

Data structures:

```text
dict: user_id -> deque[timestamps]
```

Code:

```python
from collections import defaultdict, deque

class SlidingWindowRateLimiter:
    def __init__(self, limit, window):
        self.limit = limit
        self.window = window
        self.requests = defaultdict(deque)

    def allow(self, user_id, timestamp):
        q = self.requests[user_id]
        cutoff = timestamp - self.window

        while q and q[0] <= cutoff:
            q.popleft()

        if len(q) >= self.limit:
            return False

        q.append(timestamp)
        return True
```

Complexity:

```text
amortized O(1) per request
each timestamp is added once and removed once
memory O(number of requests inside window)
```

## Approximate O(1) Sliding Window Counter

Must mention this in interview.

Instead of storing every timestamp, keep buckets.

Example:

```text
window = 60 seconds
bucket_size = 1 second
store count per second bucket
```

Data structures:

```text
dict: user_id -> circular array/bucket map
```

Tradeoff:

```text
Exact deque solution is precise but can use high memory under heavy traffic.
Approximate bucket solution is O(1) memory per user per bucket count, but has boundary approximation error.
```

Interview sentence:

```text
For exact correctness, I would use a deque of timestamps. If traffic is huge and approximate limits are acceptable, I would use a sliding-window counter with fixed time buckets to reduce memory.
```

---

# Pattern 3: Dict as Source of Truth

## Problems Covered

```text
Order manager
Trade reconciliation
Position tracker
Risk checker
Execution state machine
Subscription manager
Feature store
In-memory time-series metadata
```

## Crux

When objects are identified by IDs, use a hash table.

## Must Talk About

```text
O(1) average lookup by id
O(1) update/delete
good for source-of-truth state
combine with heap/deque/list for secondary queries
```

Examples:

```python
orders = {}       # order_id -> Order
positions = {}    # symbol -> Position
states = {}       # order_id -> current_state
quotes = {}       # symbol -> latest_quote
```

Strong phrase:

```text
Without a dictionary, cancel/update/query by id would require scanning all records, which is O(n).
```

---

# Pattern 4: Sorted List + Bisect / Ordered Structure

## Problems Covered

```text
Time-based key-value store
Quote-trade alignment
Find latest quote before trade
Option chain nearest strike
Nearest expiry
Time-series get_at_or_before
Range queries
```

## Crux

Use sorted arrays when data is naturally ordered by timestamp/price/strike.

## Must Talk About

```text
binary search gives O(log n) lookup
append is O(1) if timestamps arrive sorted
out-of-order insert is O(n)
for heavy ordered mutation, use BST/sorted container
```

## Example: Time-Based Key-Value Store

```python
from bisect import bisect_right
from collections import defaultdict

class TimeMap:
    def __init__(self):
        self.data = defaultdict(list)

    def set(self, key, value, timestamp):
        self.data[key].append((timestamp, value))

    def get(self, key, timestamp):
        arr = self.data[key]
        i = bisect_right(arr, (timestamp, chr(255))) - 1
        if i < 0:
            return None
        return arr[i][1]
```

## Interview Note

```text
This assumes timestamps for a key are inserted in increasing order.
If not, I need insort or batch sort, but insertion becomes O(n).
```

---

# Problem Family: Order Book

## Problems

```text
Simplified order book
Order manager
Market data order book builder
Best bid/ask service
Depth query
Order modify/cancel
FIFO at same price
```

## Crux

Need fast access by order ID and fast best-price query.

## Example

```python
import heapq
from dataclasses import dataclass

@dataclass
class Order:
    oid: int
    side: str        # "B" or "S"
    price: float
    qty: int

class OrderBook:
    def __init__(self):
        self.orders = {}            # oid -> Order (source of truth)
        self.bids = []              # max-heap: (-price, oid)
        self.asks = []              # min-heap: (price, oid)

    def add(self, order):
        self.orders[order.oid] = order
        if order.side == "B":
            heapq.heappush(self.bids, (-order.price, order.oid))
        else:
            heapq.heappush(self.asks, (order.price, order.oid))

    def cancel(self, oid):
        self.orders.pop(oid, None)  # lazy: heap entry left stale

    def _best(self, heap, sign):
        while heap and heap[0][1] not in self.orders:
            heapq.heappop(heap)     # drop stale entries
        return sign * heap[0][0] if heap else None

    def best_bid(self):
        return self._best(self.bids, -1)

    def best_ask(self):
        return self._best(self.asks, 1)
```

## Must-Have Design

```text
dict: order_id -> Order
bids: max-heap using -price
asks: min-heap using price
price level -> deque of order IDs if FIFO needed
price -> total quantity if aggregate depth needed
```

## Must Talk About

```text
best bid = highest buy price
best ask = lowest sell price
same price uses FIFO / price-time priority
cancel/modify with heap uses lazy deletion
dictionary is source of truth
heap is index
```

## Follow-Ups

```text
Support multiple symbols
Support partial fills
Return best order, not just price
Return depth for top N levels
Support total quantity at each price
Handle invalid cancel/modify
Handle duplicate order IDs
```

## Interview Phrase

```text
For a simple implementation I’ll use heaps plus lazy deletion. If I need full depth and frequent ordered traversal of price levels, I would prefer an ordered map/BST of price levels.
```

---

# Problem Family: Matching Engine

## Problems

```text
Mini matching engine
Buyer/seller matching
Market order matching
Limit order matching
Partial fill engine
Trade execution simulator
```

## Crux

Incoming orders match against opposite side based on price-time priority.

## Example

```python
from collections import deque

class MatchingEngine:
    def __init__(self):
        # price -> FIFO deque of [oid, qty]; sorted access shown simply
        self.bids = {}   # buy resting orders
        self.asks = {}   # sell resting orders

    def submit(self, side, price, qty, oid):
        fills = []
        book = self.asks if side == "B" else self.bids
        # cross while price is acceptable and liquidity exists
        while qty > 0 and book:
            best = min(book) if side == "B" else max(book)
            if (side == "B" and best > price) or (side == "S" and best < price):
                break
            level = book[best]
            resting = level[0]
            traded = min(qty, resting[1])
            fills.append((oid, resting[0], best, traded))
            qty -= traded
            resting[1] -= traded
            if resting[1] == 0:
                level.popleft()
            if not level:
                del book[best]
        if qty > 0:                       # rest remainder on book
            rest_book = self.bids if side == "B" else self.asks
            rest_book.setdefault(price, deque()).append([oid, qty])
        return fills
```

## Must-Have Design

```text
buy side: highest price first
sell side: lowest price first
within same price: FIFO
orders can partially fill
remaining quantity may rest on book
```

## Data Structures

```text
dict: order_id -> Order
heap/BST for best price
deque per price level for FIFO
```

## Must Talk About

```text
price-time priority
partial fills
remove filled orders
update remaining quantity
generate execution reports/fills
```

## Follow-Ups

```text
market orders
IOC/FOK orders
cancel after partial fill
modify priority
self-trade prevention
latency considerations
```

## Important Invariant

```text
An order is active only if it exists in the order dictionary and remaining quantity > 0.
```

---

# Problem Family: Execution Report Validator

## Problems

```text
Order state machine
Execution report validation
Duplicate/missing/out-of-order reports
Invalid order transitions
```

## Crux

Validate stream correctness and state transitions.

## Data Structures

```text
dict: order_id -> current state
set: seen report ids / sequence numbers
dict/set: valid transitions
heap: buffer out-of-order messages
```

## Must Talk About

```text
idempotency
duplicates
out-of-order reports
missing sequence numbers
state-machine validation
```

## Valid State Transition Example

```python
VALID = {
    "NEW": {"ACKED", "REJECTED"},
    "ACKED": {"PARTIALLY_FILLED", "FILLED", "CANCEL_PENDING", "CANCELLED"},
    "PARTIALLY_FILLED": {"PARTIALLY_FILLED", "FILLED", "CANCEL_PENDING", "CANCELLED"},
    "CANCEL_PENDING": {"CANCELLED", "FILLED", "PARTIALLY_FILLED"},
    "FILLED": set(),
    "CANCELLED": set(),
    "REJECTED": set(),
}
```

## Example

```python
class ExecValidator:
    def __init__(self):
        self.state = {}        # oid -> current state
        self.seen = set()      # dedupe by report id

    def apply(self, oid, report_id, new_state):
        if report_id in self.seen:
            return "DUPLICATE"
        self.seen.add(report_id)

        cur = self.state.get(oid, "NEW")
        if new_state not in VALID.get(cur, set()):
            return f"INVALID {cur} -> {new_state}"

        self.state[oid] = new_state
        return "OK"
```

## Must Say

```text
A terminal state like FILLED/CANCELLED/REJECTED should not transition to another state.
```

## Follow-Ups

```text
Duplicate reports should be ignored or flagged
Out-of-order reports may need buffering
Missing reports may require gap detection
Fills after cancel request may still be valid
```

---

# Problem Family: Market Data Gap Detector

## Problems

```text
Market data sequence tracker
Duplicate update detector
Missing message detector
Out-of-order event buffer
Replay request manager
```

## Crux

Sequence numbers should progress continuously.

## Example

```python
import heapq

class GapDetector:
    def __init__(self):
        self.expected = {}     # symbol -> next expected seq
        self.buffer = {}       # symbol -> min-heap of buffered seqs

    def process(self, symbol, seq):
        exp = self.expected.get(symbol, seq)   # first seq seen sets baseline
        buf = self.buffer.setdefault(symbol, [])

        if seq < exp:
            return "DUPLICATE_OR_LATE"
        if seq > exp:
            heapq.heappush(buf, seq)           # gap: hold ahead-of-time msgs
            return "GAP"

        # seq == exp: advance, then drain any contiguous buffered msgs
        exp += 1
        while buf and buf[0] == exp:
            heapq.heappop(buf)
            exp += 1
        self.expected[symbol] = exp
        return "OK"
```

## Data Structures

```text
dict: symbol -> expected_seq
dict: symbol -> set of seen seqs
dict: symbol -> min-heap buffered messages
```

## Must Talk About

```text
per-symbol vs global sequence numbers
duplicates
gaps
late arrivals
out-of-order tolerance
when to request replay
```

## Streaming Strategy

```text
If seq == expected: process and advance expected
If seq < expected: duplicate or late
If seq > expected: gap detected; buffer or request replay
```

## Follow-Ups

```text
Allow out-of-order messages within a time window
Emit gap only after timeout
Recover from snapshot
Replay missing range
```

---

# Problem Family: Market Data Deduplicator

## Problems

```text
Deduplicate market updates
Deduplicate orders
Replay-safe processor
Idempotent event processor
```

## Crux

Avoid processing the same event twice.

## Example

```python
from collections import OrderedDict

class Deduplicator:
    def __init__(self, max_size=100_000):
        self.seen = OrderedDict()      # bounded LRU set of event ids
        self.max_size = max_size

    def is_new(self, event_id):
        if event_id in self.seen:
            self.seen.move_to_end(event_id)
            return False
        self.seen[event_id] = None
        if len(self.seen) > self.max_size:
            self.seen.popitem(last=False)   # evict oldest to bound memory
        return True
```

## Data Structures

```text
set of event IDs
dict: symbol -> last processed sequence
LRU/TTL set for bounded memory
```

## Must Talk About

```text
global unique id vs composite key
memory growth of seen set
TTL-based cleanup
idempotency
```

## Follow-Ups

```text
What if duplicate arrives after long delay?
How much history do we store?
How do we dedupe without unique IDs?
```

---

# Problem Family: Event Log / Snapshot / Replay

## Problems

```text
Reconstruct current state from event log
Snapshot and rollback system
Historical data replay engine
Checkpointed event processor
```

## Crux

Events mutate state; snapshots allow faster recovery.

## Example

```python
import copy

class EventStore:
    def __init__(self, snapshot_every=100):
        self.log = []                  # full event log (source of truth)
        self.snapshots = []            # (index, state_copy)
        self.snapshot_every = snapshot_every

    def append(self, event):
        self.log.append(event)
        if len(self.log) % self.snapshot_every == 0:
            self.snapshots.append((len(self.log), copy.deepcopy(self._build(len(self.log)))))

    def _apply(self, state, event):
        state[event["key"]] = event["value"]   # example reducer
        return state

    def _build(self, upto):
        # replay from nearest snapshot <= upto, then forward
        state, start = {}, 0
        for idx, snap in self.snapshots:
            if idx <= upto:
                state, start = copy.deepcopy(snap), idx
        for event in self.log[start:upto]:
            self._apply(state, event)
        return state

    def state_at(self, upto):
        return self._build(upto)
```

## Data Structures

```text
list: event log
dict: current state
list/dict: snapshots
bisect for seek by timestamp
heap for merging multiple event streams
```

## Must Talk About

```text
event sourcing
source of truth can be event log or materialized state
snapshot every N events
replay from nearest snapshot
tradeoff between storage and recovery time
```

## Follow-Ups

```text
rollback last K events
restore state at timestamp T
compact old logs
handle corrupted events
```

---

# Problem Family: Time-Based Key-Value Store

## Problems

```text
set(key, value, timestamp)
get(key, timestamp)
latest value at or before timestamp
historical config store
time-series state query
```

## Crux

For each key, maintain timestamp-sorted values and binary search.

## Example

```python
from bisect import bisect_right
from collections import defaultdict

class TimeMap:
    def __init__(self):
        self.data = defaultdict(list)        # key -> [(ts, value)] sorted by ts

    def set(self, key, value, ts):
        self.data[key].append((ts, value))   # O(1) if ts increasing

    def get(self, key, ts):
        arr = self.data[key]
        i = bisect_right(arr, (ts, chr(255))) - 1   # latest ts <= query ts
        return arr[i][1] if i >= 0 else None
```

## Data Structures

```text
dict: key -> list[(timestamp, value)]
bisect for get_at_or_before
```

## Must Talk About

```text
append is efficient if timestamps are increasing
binary search query O(log n)
out-of-order insert costs O(n)
```

## Follow-Ups

```text
delete at timestamp
range query
compaction
out-of-order timestamps
latest snapshot
```

---

# Problem Family: TTL Cache / Expiring Orders

## Problems

```text
TTL cache
Expiring order store
Delayed cleanup
Session expiry
Temporary market data cache
```

## Crux

Need lookup by ID and efficient expiry by time.

## Example

```python
import heapq

class TTLCache:
    def __init__(self):
        self.store = {}        # key -> (value, expiry)
        self.heap = []         # (expiry, key) for cheap earliest-expiry scan

    def set(self, key, value, expiry):
        self.store[key] = (value, expiry)
        heapq.heappush(self.heap, (expiry, key))   # old entries become stale

    def get(self, key, now):
        item = self.store.get(key)
        if not item or item[1] <= now:
            self.store.pop(key, None)
            return None
        return item[0]

    def purge(self, now):
        while self.heap and self.heap[0][0] <= now:
            expiry, key = heapq.heappop(self.heap)
            cur = self.store.get(key)
            if cur and cur[1] == expiry:    # skip stale (re-set) entries
                del self.store[key]
```

## Data Structures

```text
dict: key -> value, expiry
min-heap: expiry_time, key
lazy deletion for updated/deleted keys
```

## Must Talk About

```text
dict gives O(1) lookup
heap gives earliest expiry
updated expiry creates stale heap entries
clean lazily
```

## Follow-Ups

```text
manual cleanup vs cleanup on access
memory growth due to stale heap entries
periodic heap rebuild
TTL update
delete before expiry
```

---

# Problem Family: LRU Cache

## Problems

```text
LRU cache
Recent unique events
Research dataset cache
Most recent N objects
```

## Crux

Need O(1) lookup and O(1) recency update.

## Data Structures

```text
dict: key -> node
doubly linked list for recency order
or OrderedDict in Python
```

## Must Talk About

```text
dict alone is not enough because it does not efficiently represent recency moves in all languages/designs
linked list allows O(1) remove and move-to-front
evict from tail
```

## Follow-Ups

```text
evict by memory size instead of count
TTL + LRU
pin important entries
thread safety
```

## Python Shortcut

```python
from collections import OrderedDict

class LRUCache:
    def __init__(self, capacity):
        self.capacity = capacity
        self.data = OrderedDict()

    def get(self, key):
        if key not in self.data:
            return None
        self.data.move_to_end(key)
        return self.data[key]

    def put(self, key, value):
        if key in self.data:
            self.data.move_to_end(key)
        self.data[key] = value

        if len(self.data) > self.capacity:
            self.data.popitem(last=False)
```

Interview note:

```text
I can use OrderedDict in Python, but I understand the underlying design is hash map plus doubly linked list.
```

---

# Problem Family: LFU Cache

## Problems

```text
Least frequently used cache
Frequency-based research cache
Hot dataset cache
```

## Crux

Evict least frequently used; tie-break by recency.

## Example

```python
from collections import defaultdict, OrderedDict

class LFUCache:
    def __init__(self, capacity):
        self.cap = capacity
        self.vals = {}                          # key -> value
        self.freq = {}                          # key -> frequency
        self.buckets = defaultdict(OrderedDict)  # freq -> keys (LRU order)
        self.min_freq = 0

    def _bump(self, key):
        f = self.freq[key]
        del self.buckets[f][key]
        if not self.buckets[f]:
            del self.buckets[f]
            if self.min_freq == f:
                self.min_freq += 1
        self.freq[key] = f + 1
        self.buckets[f + 1][key] = None

    def get(self, key):
        if key not in self.vals:
            return None
        self._bump(key)
        return self.vals[key]

    def put(self, key, value):
        if self.cap == 0:
            return
        if key in self.vals:
            self.vals[key] = value
            self._bump(key)
            return
        if len(self.vals) >= self.cap:
            evict, _ = self.buckets[self.min_freq].popitem(last=False)
            del self.vals[evict]
            del self.freq[evict]
        self.vals[key] = value
        self.freq[key] = 1
        self.buckets[1][key] = None
        self.min_freq = 1
```

## Data Structures

```text
dict: key -> node/value/frequency
dict: frequency -> ordered set / linked list
min_frequency tracker
```

## Must Talk About

```text
frequency update on every get/put
tie-break by LRU within same frequency
min_frequency must be updated carefully
```

## Follow-Ups

```text
capacity zero
frequency overflow
decay old frequencies over time
```

---

# Problem Family: Rolling Statistics / Rolling Features

## Problems

```text
Rolling moving average
Rolling VWAP
Rolling realized volatility
Rolling max/min
Rolling spread
Rolling order imbalance
Feature calculator
```

## Crux

Avoid recomputing over the full window on every query.

## Example

```python
from collections import deque

class RollingVWAP:
    def __init__(self, window):
        self.window = window
        self.events = deque()      # (ts, price, qty)
        self.pv = 0.0              # running sum(price * qty)
        self.vol = 0.0            # running sum(qty)

    def add(self, ts, price, qty):
        self.events.append((ts, price, qty))
        self.pv += price * qty
        self.vol += qty
        cutoff = ts - self.window
        while self.events and self.events[0][0] <= cutoff:
            _, p, q = self.events.popleft()
            self.pv -= p * q       # keep aggregates in sync with deque
            self.vol -= q

    def vwap(self):
        return self.pv / self.vol if self.vol else None
```

## Data Structures

```text
dict: symbol -> SymbolState
deque: recent events
running sums
running sum of squares
monotonic deque for rolling max/min
```

## Must Talk About

```text
append new event
remove expired event
update running aggregates
query in O(1)
```

## VWAP Formula

```text
VWAP = sum(price * quantity) / sum(quantity)
```

## Realized Volatility

```text
returns = log(price_t / price_{t-1})
rolling volatility = std(returns) over window
```

## Follow-Ups

```text
time-based vs count-based window
late/out-of-order events
warm-up period
per-symbol state
memory cleanup
```

---

# Problem Family: Tick-to-Bar / OHLCV Aggregator

## Problems

```text
Trade stream to 1-second bars
Trade stream to 1-minute bars
OHLCV builder
Multi-interval bar aggregator
```

## Crux

Group trades into time buckets.

## Example

```python
class BarAggregator:
    def __init__(self, interval):
        self.interval = interval
        self.bars = {}     # (symbol, bar_start) -> bar dict

    def on_trade(self, symbol, ts, price, qty):
        start = ts - ts % self.interval
        key = (symbol, start)
        bar = self.bars.get(key)
        if bar is None:
            self.bars[key] = {
                "open": price, "high": price, "low": price,
                "close": price, "volume": qty,
            }
        else:
            bar["high"] = max(bar["high"], price)
            bar["low"] = min(bar["low"], price)
            bar["close"] = price          # latest trade in bucket
            bar["volume"] += qty
```

## Data Structures

```text
dict: (symbol, interval) -> current bar
dict: symbol -> completed bars
```

## Must Talk About

```text
bar_start = timestamp - timestamp % interval
open = first trade price
high = max price
low = min price
close = latest trade price
volume = sum qty
VWAP = sum(price * qty) / sum(qty)
```

## Follow-Ups

```text
late trades
missing intervals
multiple symbols
multiple intervals
whether to revise already emitted bars
```

---

# Problem Family: Quote-Trade Aligner

## Problems

```text
Align each trade with latest quote
Find quote before trade timestamp
Compute slippage/spread at trade time
```

## Crux

For each trade, find latest quote with timestamp <= trade timestamp.

## Example

```python
from bisect import bisect_right

class QuoteTradeAligner:
    def __init__(self):
        self.quotes = {}   # symbol -> sorted [(ts, bid, ask)]

    def add_quote(self, symbol, ts, bid, ask):
        self.quotes.setdefault(symbol, []).append((ts, bid, ask))

    def quote_at(self, symbol, trade_ts):
        arr = self.quotes.get(symbol, [])
        i = bisect_right(arr, (trade_ts, float("inf"), float("inf"))) - 1
        return arr[i] if i >= 0 else None     # None if trade precedes quotes
```

## Data Structures

```text
dict: symbol -> sorted list of quotes
bisect by timestamp
```

## Must Talk About

```text
batch mode: sort quotes and binary search
streaming mode: maintain latest quote per symbol
out-of-order data complicates streaming
staleness threshold may be needed
```

## Follow-Ups

```text
trade before any quote
stale quote
out-of-order quotes
exchange timestamp vs receive timestamp
multiple venues
```

---

# Problem Family: Position and PnL Tracker

## Problems

```text
Position tracker
Average price calculator
Realized PnL
Unrealized PnL
Portfolio state
```

## Crux

Track position per symbol and update carefully on buys/sells.

## Example

```python
class Position:
    def __init__(self):
        self.qty = 0          # signed: + long, - short
        self.avg = 0.0        # average entry price
        self.realized = 0.0

    def trade(self, side, price, qty):
        signed = qty if side == "B" else -qty
        if self.qty == 0 or (self.qty > 0) == (signed > 0):
            # opening or increasing: weighted-average the entry price
            total = abs(self.qty) + qty
            self.avg = (self.avg * abs(self.qty) + price * qty) / total
            self.qty += signed
        else:
            # reducing/closing: realize PnL on the closed amount
            closed = min(qty, abs(self.qty))
            pnl = (price - self.avg) * closed * (1 if self.qty > 0 else -1)
            self.realized += pnl
            self.qty += signed
            if self.qty != 0 and (self.qty > 0) != (signed < 0):
                self.avg = price     # flipped long<->short; reset basis

    def unrealized(self, mark):
        return (mark - self.avg) * self.qty
```

## Data Structures

```text
dict: symbol -> Position
dict: symbol -> latest market price
```

## Must Talk About

```text
current quantity
average entry price
realized PnL when reducing/closing position
unrealized PnL from mark-to-market
long-to-short and short-to-long crossing
```

## Follow-Ups

```text
fees
multiple currencies
short positions
partial close
corporate actions
mark price updates
```

## Important Edge Case

```text
Buy 100, sell 150 means close long 100 and open short 50.
```

---

# Problem Family: Risk Limit Checker

## Problems

```text
Pre-trade risk checks
Position limit checker
Order rate limit checker
Exposure checker
Max notional checker
```

## Crux

Before accepting order, simulate its effect and check limits.

## Example

```python
class RiskChecker:
    def __init__(self, max_pos, max_notional):
        self.positions = {}     # symbol -> qty
        self.max_pos = max_pos
        self.max_notional = max_notional

    def check_and_apply(self, symbol, side, price, qty):
        signed = qty if side == "B" else -qty
        new_pos = self.positions.get(symbol, 0) + signed
        # check BEFORE mutating state so reject leaves state untouched
        if abs(new_pos) > self.max_pos:
            return False, "POSITION_LIMIT"
        if price * qty > self.max_notional:
            return False, "NOTIONAL_LIMIT"
        self.positions[symbol] = new_pos
        return True, "OK"
```

## Data Structures

```text
dict: symbol -> current position
dict: trader -> exposure
deque for rolling order rate
config dict for limits
```

## Must Talk About

```text
check before updating state
atomic accept/reject
per-symbol limits
global limits
rolling rate limits
notional = price * quantity
```

## Follow-Ups

```text
per-trader limits
firm-level limits
daily loss limit
cancel/reduce exposure
concurrency/race conditions
```

---

# Problem Family: Trade Reconciliation

## Problems

```text
Compare internal trades with exchange trades
Detect missing trades
Detect duplicates
Detect mismatches
Fuzzy trade matching
```

## Crux

Join two trade sources and report differences.

## Example

```python
def reconcile(internal, external):
    # each is {trade_id: trade_dict}; report missing/extra/mismatched
    result = {"missing": [], "extra": [], "mismatch": []}
    for tid, t in internal.items():
        if tid not in external:
            result["missing"].append(tid)          # we have it, venue doesn't
        elif t["qty"] != external[tid]["qty"] or t["price"] != external[tid]["price"]:
            result["mismatch"].append(tid)
    for tid in external:
        if tid not in internal:
            result["extra"].append(tid)            # venue has it, we don't
    return result
```

## Data Structures

```text
dict: trade_id -> Trade
Counter: trade_id counts
dict: composite_key -> list of trades
```

## Must Talk About

```text
exact matching by trade_id if available
fuzzy matching if no unique id
tolerance for price/time differences
duplicate detection
clear mismatch categories
```

## Follow-Ups

```text
no unique trade id
many-to-one matches
partial fills
timestamp tolerance
price rounding differences
```

---

# Problem Family: Data Quality Validator

## Problems

```text
Validate research dataset
Detect bad market data
Detect crossed markets
Detect duplicate rows
Detect missing timestamps
Detect outliers
```

## Crux

Build pluggable validation rules.

## Example

```python
class DataQualityValidator:
    def __init__(self):
        self.rules = []     # list of (name, fn) where fn(row) -> bool

    def add_rule(self, name, fn):
        self.rules.append((name, fn))

    def validate(self, row):
        # collect-all: return every failing rule, not just the first
        return [name for name, fn in self.rules if not fn(row)]

v = DataQualityValidator()
v.add_rule("positive_price", lambda r: r["price"] > 0)
v.add_rule("not_crossed", lambda r: r["bid"] <= r["ask"])
v.add_rule("sane_spread", lambda r: r["ask"] - r["bid"] < 0.1 * r["ask"])
# v.validate({"price": 10, "bid": 11, "ask": 10}) -> ["not_crossed"]
```

## Data Structures

```text
set for duplicate keys
dict: symbol -> previous row
list of validation errors
rule objects/functions
```

## Must Talk About

```text
fail-fast vs collect-all errors
severity levels
batch vs streaming validation
rule extensibility
```

## Common Rules

```text
price must be positive
bid <= ask
timestamp should be monotonic
no duplicate primary keys
spread should not be absurdly wide
price jump should be within threshold
```

---

# Problem Family: Feature Store / Feature Calculator

## Problems

```text
Quant feature store
Rolling feature computation
Feature dependency graph
Feature cache
```

## Crux

Compute reusable features without recomputation or lookahead bias.

## Example

```python
class FeatureStore:
    def __init__(self):
        self.defs = {}      # name -> fn(ctx)
        self.cache = {}     # (name, key) -> value

    def define(self, name, fn):
        self.defs[name] = fn

    def get(self, name, key, ctx):
        ck = (name, key)
        if ck not in self.cache:                 # memoize per (feature, key)
            self.cache[ck] = self.defs[name](ctx)
        return self.cache[ck]

fs = FeatureStore()
fs.define("spread", lambda ctx: ctx["ask"] - ctx["bid"])
fs.define("mid", lambda ctx: (ctx["ask"] + ctx["bid"]) / 2)
```

## Data Structures

```text
dict: feature_name -> function/definition
dict/cache: feature_key -> computed value
dict: symbol -> rolling state
```

## Must Talk About

```text
feature definitions
feature dependencies
cache invalidation
batch vs online computation
avoid lookahead bias
timestamp alignment
```

## Follow-Ups

```text
same feature requested repeatedly
feature versioning
different lookback windows
missing data
staleness
```

---

# Problem Family: Lazy Data Pipeline

## Problems

```text
Mini Polars/Pandas-like lazy executor
Map/filter/groupby pipeline
Chunked processing engine
```

## Crux

Store operations first; execute only on collect.

## Example

```python
class LazyFrame:
    def __init__(self, source):
        self.source = source     # iterable of rows
        self.ops = []            # deferred (kind, fn)

    def map(self, fn):
        self.ops.append(("map", fn))
        return self

    def filter(self, pred):
        self.ops.append(("filter", pred))
        return self

    def collect(self):           # execution happens only here
        def gen():
            for row in self.source:
                ok = True
                for kind, fn in self.ops:
                    if kind == "map":
                        row = fn(row)
                    elif kind == "filter" and not fn(row):
                        ok = False
                        break
                if ok:
                    yield row
        return list(gen())

# LazyFrame(range(5)).map(lambda x: x*2).filter(lambda x: x > 4).collect()
```

## Data Structures

```text
list of operations
iterator/generator chain
dict for groupby aggregation
```

## Must Talk About

```text
lazy vs eager execution
memory efficiency
streaming large files
operation pushdown
chunked processing
```

## Follow-Ups

```text
filter pushdown
projection pushdown
groupby memory pressure
parallelism
fault tolerance
```

---

# Problem Family: Parquet Partition Writer

## Problems

```text
Market data dataset writer
Partitioned file writer
Buffered writer
Small-file avoidance
```

## Crux

Buffer records by partition and flush efficiently.

## Example

```python
from collections import defaultdict

class PartitionWriter:
    def __init__(self, flush_size=1000):
        self.buffers = defaultdict(list)   # partition_key -> rows
        self.flush_size = flush_size

    def write(self, row):
        key = (row["date"], row["symbol"])   # partition by date/symbol
        buf = self.buffers[key]
        buf.append(row)
        if len(buf) >= self.flush_size:      # flush by size to avoid tiny files
            self._flush(key)

    def _flush(self, key):
        rows = self.buffers.pop(key, [])
        if rows:
            # write rows as one file under partition path key
            print(f"flush {len(rows)} rows -> {key}")

    def close(self):
        for key in list(self.buffers):
            self._flush(key)
```

## Data Structures

```text
dict: partition_key -> buffer/list
queue for flush tasks
schema metadata
```

## Must Talk About

```text
partition by date/symbol/hour
avoid too many small files
flush by size or time
schema consistency
recovery on failure
```

## Follow-Ups

```text
exactly-once vs at-least-once
deduplication
schema evolution
late-arriving data
compaction
```

---

# Problem Family: Historical Data Replay Engine

## Problems

```text
Replay historical market data
Merge multiple symbol streams
Seek to timestamp
Accelerated replay
Backtest event source
```

## Crux

Read events in timestamp order, possibly across many files/symbols.

## Example

```python
import heapq

def replay(streams):
    # streams: list of iterables, each yielding (ts, payload) in ts order
    heap = []
    iters = [iter(s) for s in streams]
    for i, it in enumerate(iters):
        first = next(it, None)
        if first is not None:
            heapq.heappush(heap, (first[0], i, first[1]))
    while heap:
        ts, i, payload = heapq.heappop(heap)
        yield ts, payload                 # globally ordered merge of K streams
        nxt = next(iters[i], None)
        if nxt is not None:
            heapq.heappush(heap, (nxt[0], i, nxt[1]))
```

## Data Structures

```text
heap: merge K sorted streams
list/array per stream
bisect for seek
event queue
```

## Must Talk About

```text
merge K sorted streams using heap
seek using binary search
streaming file reading for memory efficiency
replay clock controls speed
```

## Follow-Ups

```text
pause/resume
subscribe to symbols
speed multiplier
late/corrected events
memory limits
```

---

# Problem Family: Option Chain Store

## Problems

```text
Store option chain snapshots
Find ATM options
Find nearest strike
Find nearest expiry
Query option quote by timestamp
```

## Crux

Organize by underlying, expiry, strike, option type.

## Example

```python
from bisect import bisect_left

class OptionChain:
    def __init__(self):
        # underlying -> expiry -> sorted strike list
        self.strikes = {}

    def add(self, underlying, expiry, strike):
        d = self.strikes.setdefault(underlying, {}).setdefault(expiry, [])
        i = bisect_left(d, strike)
        if i == len(d) or d[i] != strike:
            d.insert(i, strike)

    def nearest_strike(self, underlying, expiry, spot):
        arr = self.strikes.get(underlying, {}).get(expiry, [])
        if not arr:
            return None
        i = bisect_left(arr, spot)
        cands = [arr[j] for j in (i - 1, i) if 0 <= j < len(arr)]
        return min(cands, key=lambda s: abs(s - spot))   # ATM strike
```

## Data Structures

```text
dict: contract_id -> quotes
dict: underlying -> expiry -> sorted strikes
bisect for nearest strike
sorted expiries
```

## Must Talk About

```text
ATM strike nearest to underlying price
expiry selection
missing quotes
timestamped snapshots
bid/ask/mid
```

## Follow-Ups

```text
nearest expiry
nearest strike
illiquid options
stale quotes
large option chains
```

---

# Problem Family: Strategy Signal Engine

## Problems

```text
Signal generator
Momentum strategy
Mean reversion strategy
Order imbalance signal
Multi-strategy engine
```

## Crux

Market data updates mutate feature state; strategies read features and emit signals.

## Example

```python
from collections import deque

class MomentumStrategy:
    def __init__(self, window, threshold):
        self.prices = deque(maxlen=window)
        self.threshold = threshold

    def on_price(self, price):
        self.prices.append(price)
        if len(self.prices) < self.prices.maxlen:
            return None                      # warm-up: not enough data yet
        ret = (price - self.prices[0]) / self.prices[0]
        if ret > self.threshold:
            return "BUY"
        if ret < -self.threshold:
            return "SELL"
        return None
```

## Data Structures

```text
dict: symbol -> feature state
deque for rolling windows
list/queue for signals
```

## Must Talk About

```text
strategy interface
feature sharing
backtest vs live mode
avoid lookahead bias
configurable thresholds
```

## Follow-Ups

```text
multiple strategies
signal throttling
cooldown period
conflicting signals
latency
```

---

# Problem Family: Alerting System

## Problems

```text
Price alert system
Spread alert
Volume spike alert
Volatility alert
Threshold crossing detector
```

## Crux

Efficiently trigger relevant alerts on market events.

## Example

```python
from collections import defaultdict

class AlertEngine:
    def __init__(self):
        self.alerts = defaultdict(list)   # symbol -> [(alert_id, op, level)]
        self.fired = set()

    def add(self, alert_id, symbol, op, level):
        self.alerts[symbol].append((alert_id, op, level))

    def on_price(self, symbol, price):
        triggered = []
        for alert_id, op, level in self.alerts.get(symbol, []):
            if alert_id in self.fired:
                continue                              # one-shot
            if (op == ">" and price > level) or (op == "<" and price < level):
                self.fired.add(alert_id)
                triggered.append(alert_id)
        return triggered
```

## Data Structures

```text
dict: symbol -> alerts
heap/BST by threshold
set of fired alerts
dict: alert_id -> alert
```

## Must Talk About

```text
one-shot vs repeated alerts
cooldown
cancel alert
threshold crossing direction
avoid scanning all alerts if many exist
```

## Follow-Ups

```text
many alerts per symbol
bidirectional thresholds
alert expiry
notification deduplication
```

---

# Problem Family: Research Job Scheduler

## Problems

```text
Priority job scheduler
Dependency-aware scheduler
Research compute queue
Retry failed jobs
```

## Crux

Need priority ordering and dependency readiness.

## Example

```python
import heapq

class JobScheduler:
    def __init__(self):
        self.ready = []          # min-heap: (priority, seq, job_id)
        self.indegree = {}       # job_id -> unmet dependency count
        self.deps = {}           # job_id -> dependents
        self.seq = 0

    def add(self, job_id, priority, depends_on=()):
        self.indegree[job_id] = len(depends_on)
        for d in depends_on:
            self.deps.setdefault(d, []).append((job_id, priority))
        if not depends_on:
            self._enqueue(job_id, priority)

    def _enqueue(self, job_id, priority):
        heapq.heappush(self.ready, (priority, self.seq, job_id))
        self.seq += 1

    def next_job(self):
        return heapq.heappop(self.ready)[2] if self.ready else None

    def complete(self, job_id):
        for dep, prio in self.deps.get(job_id, []):
            self.indegree[dep] -= 1
            if self.indegree[dep] == 0:      # all deps done -> now runnable
                self._enqueue(dep, prio)
```

## Data Structures

```text
heap: ready jobs by priority
dict: job_id -> Job
graph adjacency list
dict: job_id -> indegree
```

## Must Talk About

```text
heap for next job
topological dependencies
cancel/update priority with lazy deletion
retry policy
```

## Follow-Ups

```text
fairness
resource constraints
job cancellation
dependency failure
priority aging
```

---

# Problem Family: In-Memory Time-Series Store

## Problems

```text
put(symbol, timestamp, value)
get_latest(symbol)
get_range(symbol, start, end)
get_at_or_before(symbol, timestamp)
```

## Crux

Per symbol, maintain timestamp-sorted points.

## Example

```python
from bisect import bisect_left, bisect_right
from collections import defaultdict

class TimeSeriesStore:
    def __init__(self):
        self.data = defaultdict(list)   # symbol -> [(ts, value)]

    def put(self, symbol, ts, value):
        self.data[symbol].append((ts, value))   # assumes increasing ts

    def get_latest(self, symbol):
        arr = self.data.get(symbol)
        return arr[-1] if arr else None

    def get_range(self, symbol, start, end):
        arr = self.data.get(symbol, [])
        lo = bisect_left(arr, (start,))
        hi = bisect_right(arr, (end, float("inf")))
        return arr[lo:hi]                        # two bisects bound the slice
```

## Data Structures

```text
dict: symbol -> list[(timestamp, value)]
bisect for timestamp lookup/range
```

## Must Talk About

```text
append efficient if timestamps sorted
range query via two bisects
out-of-order inserts are expensive with list
compaction/downsampling for memory
```

## Follow-Ups

```text
multiple fields
compression
downsampling
out-of-order writes
memory limit
```

---

# Problem Family: Intraday Stats Service

## Problems

```text
Maintain open/high/low/last
Maintain volume
Maintain VWAP
Maintain trade count
Reset at market open
```

## Crux

Maintain running per-symbol stats.

## Example

```python
class IntradayStats:
    def __init__(self):
        self.stats = {}    # symbol -> dict

    def on_trade(self, symbol, price, qty):
        s = self.stats.get(symbol)
        if s is None:
            self.stats[symbol] = {
                "open": price, "high": price, "low": price, "last": price,
                "volume": qty, "pv": price * qty,
            }
        else:
            s["high"] = max(s["high"], price)
            s["low"] = min(s["low"], price)
            s["last"] = price
            s["volume"] += qty
            s["pv"] += price * qty

    def vwap(self, symbol):
        s = self.stats[symbol]
        return s["pv"] / s["volume"] if s["volume"] else None

    def reset(self):
        self.stats.clear()      # call at market open
```

## Data Structures

```text
dict: symbol -> SymbolStats
```

## Must Talk About

```text
open = first price
high/low update on every trade
last = latest price
volume += qty
VWAP running numerator/denominator
```

## Follow-Ups

```text
late trades
market session reset
multiple venues
snapshot export
corporate actions
```

---

# Problem Family: Multi-Venue Best Price Aggregator

## Problems

```text
Aggregate quotes across venues
Best bid/offer service
NBBO-like calculator
Venue quote expiry
```

## Crux

Maintain best bid/ask across venues per symbol.

## Example

```python
class NBBO:
    def __init__(self):
        # symbol -> {venue: (bid, ask)}  (source of truth)
        self.quotes = {}

    def update(self, symbol, venue, bid, ask):
        self.quotes.setdefault(symbol, {})[venue] = (bid, ask)

    def remove_venue(self, symbol, venue):
        self.quotes.get(symbol, {}).pop(venue, None)   # venue down/expired

    def best(self, symbol):
        book = self.quotes.get(symbol, {})
        if not book:
            return None
        best_bid = max(b for b, _ in book.values())
        best_ask = min(a for _, a in book.values())
        return best_bid, best_ask
```

## Data Structures

```text
dict: symbol -> venue -> quote
max-heap for bids
min-heap for asks
lazy deletion for stale venue quotes
```

## Must Talk About

```text
venue quote is source of truth
heap gives best price
stale heap entries cleaned lazily
venue quote expiry
tie-breaking by venue priority or quantity
```

## Follow-Ups

```text
venue goes down
quote expires
aggregate quantity at best price
crossed market across venues
```

---

# Problem Family: Outlier Detector

## Problems

```text
Price jump detector
Rolling z-score detector
Spread outlier detector
Bad tick detector
Volatility spike detector
```

## Crux

Use rolling stats and rules.

## Example

```python
from collections import deque
import statistics

class ZScoreOutlier:
    def __init__(self, window, threshold=3.0):
        self.prices = deque(maxlen=window)
        self.threshold = threshold

    def check(self, price):
        if len(self.prices) < self.prices.maxlen:
            self.prices.append(price)
            return False                      # warm-up period
        mean = statistics.fmean(self.prices)
        std = statistics.pstdev(self.prices)
        z = (price - mean) / std if std else 0.0
        self.prices.append(price)
        return abs(z) > self.threshold        # True => likely bad tick/spike
```

## Data Structures

```text
dict: symbol -> rolling state
deque for recent prices
running mean/variance
```

## Must Talk About

```text
warm-up period
per-symbol thresholds
avoid alert spam
rolling z-score
data quality vs trading signal
```

## Follow-Ups

```text
suppress repeated alerts
robust statistics
median/MAD instead of mean/std
late data
```

---

# Problem Family: Market Data Subscription Manager

## Problems

```text
Subscribe client to symbol
Unsubscribe client from symbol
Publish market event to subscribers
Snapshot on subscribe
```

## Crux

Need efficient lookup in both directions.

## Example

```python
from collections import defaultdict

class SubscriptionManager:
    def __init__(self):
        self.subs = defaultdict(set)     # symbol -> client_ids
        self.clients = defaultdict(set)  # client_id -> symbols

    def subscribe(self, client, symbol):
        self.subs[symbol].add(client)
        self.clients[client].add(symbol)

    def unsubscribe(self, client, symbol):
        self.subs[symbol].discard(client)
        self.clients[client].discard(symbol)

    def disconnect(self, client):
        for symbol in self.clients.pop(client, set()):
            self.subs[symbol].discard(client)   # clean both indexes

    def publish(self, symbol, event):
        return [(c, event) for c in self.subs.get(symbol, ())]
```

## Data Structures

```text
dict: symbol -> set(client_ids)
dict: client_id -> set(symbols)
```

## Must Talk About

```text
two-way index
fast unsubscribe
slow consumer/backpressure
snapshot then stream model
```

## Follow-Ups

```text
wildcard subscriptions
client disconnect
backpressure
message ordering
```

---

# Problem Family: Top K Active Symbols

## Problems

```text
Top K by volume
Top K by trade count
Most active symbols
Leaderboard
```

## Crux

Counts update frequently; top K queried repeatedly.

## Example

```python
import heapq
from collections import defaultdict

class TopKSymbols:
    def __init__(self):
        self.counts = defaultdict(int)   # symbol -> count (source of truth)

    def record(self, symbol, qty=1):
        self.counts[symbol] += qty

    def top_k(self, k):
        # nlargest is O(n log k); good when queried less often than updates
        return heapq.nlargest(k, self.counts.items(), key=lambda kv: kv[1])
```

## Data Structures

```text
dict: symbol -> count
heap for top K
lazy deletion for changed counts
```

## Must Talk About

```text
exact top K vs approximate top K
heap with stale entries
if every query asks top K, may need stronger ordered structure
```

## Follow-Ups

```text
decreasing counts
sliding-window top K
heavy hitters approximation
Count-Min Sketch
```

---

# Problem Family: Median from Data Stream

## Problems

```text
Running median
Sliding window median
Median price over recent trades
```

## Crux

Split numbers into two halves.

## Example

```python
import heapq

class MedianFinder:
    def __init__(self):
        self.lo = []    # max-heap (negated): smaller half
        self.hi = []    # min-heap: larger half

    def add(self, x):
        heapq.heappush(self.lo, -heapq.heappushpop(self.hi, x))
        if len(self.lo) > len(self.hi):          # rebalance sizes
            heapq.heappush(self.hi, -heapq.heappop(self.lo))

    def median(self):
        if len(self.hi) > len(self.lo):
            return self.hi[0]
        return (self.hi[0] - self.lo[0]) / 2     # even count: average tops
```

## Data Structures

```text
max-heap for lower half
min-heap for upper half
lazy deletion for sliding-window removals
```

## Must Talk About

```text
lower half has smaller values
upper half has larger values
balance heap sizes
median from heap tops
sliding window needs lazy deletion
```

## Follow-Ups

```text
duplicates
remove arbitrary number
window expiration
rebalance after deletion
```

---

# Problem Family: Task Scheduler

## Problems

```text
Run next task by priority/time
Cancel task
Modify priority
Delayed event processor
```

## Crux

Need efficient next-task retrieval and task identity lookup.

## Example

```python
import heapq
import itertools

class TaskScheduler:
    def __init__(self):
        self.heap = []                  # (priority, seq, task_id)
        self.active = {}                # task_id -> priority
        self.counter = itertools.count()  # tie-break by insertion order

    def add(self, task_id, priority):
        self.active[task_id] = priority
        heapq.heappush(self.heap, (priority, next(self.counter), task_id))

    def cancel(self, task_id):
        self.active.pop(task_id, None)  # lazy deletion

    def pop_next(self):
        while self.heap:
            priority, _, task_id = heapq.heappop(self.heap)
            if self.active.get(task_id) == priority:   # skip stale entries
                del self.active[task_id]
                return task_id
        return None
```

## Data Structures

```text
heap: priority/time
dict: task_id -> task
lazy deletion
```

## Must Talk About

```text
heap for next task
dict for cancel/modify
tie-break by insertion sequence
lazy deletion
```

## Follow-Ups

```text
run all ready tasks
cancel arbitrary task
change priority
retry failed tasks
```

---

# Problem Family: Job Dependency Scheduler

## Problems

```text
Topological job scheduler
Dependency graph
Build system
Research pipeline execution
```

## Crux

A job can run only when all dependencies are complete.

## Example

```python
from collections import deque

def topological_order(jobs, edges):
    # jobs: iterable of ids; edges: list of (a, b) meaning a must run before b
    graph = {j: [] for j in jobs}
    indeg = {j: 0 for j in jobs}
    for a, b in edges:
        graph[a].append(b)
        indeg[b] += 1

    ready = deque(j for j in jobs if indeg[j] == 0)
    order = []
    while ready:
        j = ready.popleft()
        order.append(j)
        for nxt in graph[j]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                ready.append(nxt)

    if len(order) != len(graph):
        raise ValueError("cycle detected")     # not all jobs scheduled
    return order
```

## Data Structures

```text
dict: job -> list of dependent jobs
dict: job -> indegree
deque/heap for ready jobs
```

## Must Talk About

```text
topological sort
cycle detection
priority among ready jobs
```

## Follow-Ups

```text
dynamic dependency addition
failed dependency
retry
priority scheduling
```

---

# Problem Family: Trade / Quote / Order Reconciliation

## Problems

```text
Compare two event streams
Find missing orders/trades
Find duplicate executions
Find mismatched quantities
```

## Crux

Use IDs/composite keys to match records.

## Example

```python
from collections import Counter

def match_streams(a, b, key=lambda r: r["id"]):
    # exact match by key; surplus counts reveal duplicates/missing
    ca, cb = Counter(key(r) for r in a), Counter(key(r) for r in b)
    return {
        "only_in_a": list((ca - cb).elements()),
        "only_in_b": list((cb - ca).elements()),
        "matched": list((ca & cb).elements()),
    }
```

## Data Structures

```text
dict
Counter
defaultdict(list)
```

## Must Talk About

```text
exact matching if unique ID exists
fuzzy matching if no ID
tolerance on timestamp/price
ambiguous matches
```

---

# Problem Family: Price Alert / Threshold Crossing

## Problems

```text
Alert when price crosses X
Alert when spread exceeds Y
Alert when volatility spikes
```

## Crux

Efficient alert lookup and one-shot triggering.

## Example

```python
class CrossingDetector:
    def __init__(self, level):
        self.level = level
        self.prev = None

    def update(self, price):
        # crossing depends on previous AND current value, not just current
        crossed_up = self.prev is not None and self.prev < self.level <= price
        crossed_dn = self.prev is not None and self.prev > self.level >= price
        self.prev = price
        if crossed_up:
            return "CROSS_UP"
        if crossed_dn:
            return "CROSS_DOWN"
        return None
```

## Data Structures

```text
dict: symbol -> alerts
BST/heap if many threshold alerts
set fired_alerts
```

## Must Talk About

```text
crossing means previous value and current value matter
not just current value
one-shot vs repeating alert
cancel alert
```

---

# What to Say for Each Data Structure

## Dynamic Array / List

```text
Use when I need fast append and indexed access.
Avoid frequent front/middle deletion.
Good for event logs, sorted timestamp arrays, completed bars.
```

## Deque

```text
Use for queues and sliding windows.
append and popleft are O(1).
Ideal for recent events, rate limiter, rolling stats.
```

## Hash Table

```text
Use for identity-based lookup.
It is usually the source of truth.
Great for order_id, symbol, user_id, job_id, trade_id.
```

## Heap

```text
Use when I need repeated min/max.
Not good for arbitrary deletion.
Use lazy deletion with dict.
```

## Linked List

```text
Use when I need O(1) removal/reordering after locating node.
Classic example: LRU cache.
```

## BST / Ordered Map

```text
Use when I need ordered traversal, range queries, nearest neighbor, rank.
Python does not have built-in balanced BST.
For light workloads, sorted list + bisect may work.
```

---

# Common Clarifying Questions

Ask these early:

```text
What are the expected number of events/operations?
Are operations online or batch?
Can messages arrive out of order?
Can there be duplicates?
Should invalid operations raise errors or be ignored?
Do we need exact answer or approximate answer is acceptable?
Are timestamps guaranteed increasing?
Do we need per-symbol state?
Should ties preserve FIFO?
What are the latency/memory expectations?
```

---

# Common Invariants to State

```text
Dictionary contains only current active state.
Heap may contain stale entries.
Before returning heap top, stale entries are removed.
Deque contains only events within active window.
Running sums match exactly the contents of the deque.
For each order, remaining_qty >= 0.
Terminal order states cannot transition further.
Sequence tracker expected_seq is the next unprocessed sequence.
```

---

# Common Edge Cases

```text
empty state
duplicate ID
cancel missing ID
modify missing ID
zero quantity
negative price
timestamp out of order
duplicate event
late event
stale heap entry
all entries expired
same price tie
partial fill
long-to-short position crossing
trade before any quote
no data for symbol
```

---

# Interview Phrases to Use

## For Heap Lazy Deletion

```text
Heap does not support efficient arbitrary deletion, so I’ll use lazy deletion. The dictionary is the source of truth, and the heap is an index that may contain stale entries.
```

## For Rate Limiter

```text
For exact sliding-window rate limiting, I’ll store timestamps in a deque per user and evict expired timestamps from the left. This gives amortized O(1). If approximate limits are acceptable, I can use fixed time buckets to reduce memory.
```

## For Rolling Window

```text
I’ll maintain a deque of active events and running aggregates. Each event is inserted once and removed once, so the amortized cost is O(1).
```

## For Ordered Queries

```text
If I only need latest timestamp <= T, sorted arrays plus binary search are efficient. If I need frequent ordered insert/delete/range queries, I’d prefer a balanced BST or sorted container.
```

## For Order Book

```text
The source of truth is order_id to order. For best bid/ask I’ll maintain price indexes. If full depth traversal is needed, an ordered price-level structure is better than just heaps.
```

## For Backtesting

```text
The most important thing is to avoid lookahead bias: at timestamp T, the strategy can only use data available up to T.
```

## For Data Quality

```text
I would design validation rules as pluggable checks so we can add new checks without changing the core engine.
```

---

# Highest ROI Problems to Practice Deeply

Practice these end-to-end in Python:

```text
1. Order book with add/cancel/modify/best bid/best ask
2. Matching engine with partial fills and FIFO
3. Execution report state machine
4. Market data sequence gap detector
5. Sliding-window rate limiter
6. Rolling VWAP and volatility calculator
7. Quote-trade aligner
8. Time-based key-value store
9. TTL cache with lazy deletion
10. LRU cache
11. Position and PnL tracker
12. Risk limit checker
13. Tick-to-bar OHLCV aggregator
14. Historical data replay engine
15. Multi-venue best price aggregator
```

---

# Final Mental Model

Most IMC Quant Python Developer LLD problems reduce to one of these patterns:

```text
Identity lookup        -> dict
Best min/max           -> heap
Recent window          -> deque
Historical timestamp   -> sorted list + bisect
Recency eviction       -> dict + linked list
Ordered price levels   -> BST / sorted structure
Per-symbol state       -> dict of state objects
Streaming validation   -> dict + set + heap/deque
```

The winning interview behavior is:

```text
Don’t just code.
Explain what must be fast.
Pick data structures accordingly.
State invariants.
Handle edge cases.
Discuss tradeoffs.
Then code cleanly.
```
