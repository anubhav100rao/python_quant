# Order Book Reconstruction — Task Ladder

Work top-to-bottom. This mirrors how the IMC RLPS round escalates: start with a
bug fix to get oriented, then implement features, then the curveballs. Run the
matching test group after each task. **Talk out loud** as you go — they grade
your reasoning as much as your code.

| # | Task | File | Tests |
|---|------|------|-------|
| 0 | **Bug fix:** lazy deletion. Implement `_clean_top`, route `best_bid`/`best_ask` through it so cancels don't leave a stale top. | `order_book.py` | `pytest tests/ -k task0` |
| 1 | `cancel(order_id, qty=None)` — partial and full. | `order_book.py` | `-k task1` |
| 2 | `modify(order_id, new_price, new_qty)` — handle price-time **priority**. | `order_book.py` | `-k task2` |
| 3 | `mid`, `spread`, `volume_at_price`. | `order_book.py` | `-k task3` |
| 4 | `top_k(side, k)` — top-N levels, best first. | `order_book.py` | `-k task4` |
| 5 | **Policy:** invalid cancel/modify — raise vs ignore. | `order_book.py` | (discuss) |
| 6 | `get_vwap(side, quantity)` — walk levels, no mutation. | `order_book.py` | `-k task6` |
| 7 | `execute_market_order(side, qty)` — sweep & fill, mutates. | `order_book.py` | `-k task7` |
| 8 | **Refactor:** swap `heapq` → `sortedcontainers.SortedDict`. | `order_book.py` | full suite still green |
| 9 | **Feed:** snapshot + incremental with `seq` gaps/dupes. | `feed.py` | `-k task9` |

## Talking points the interviewer will fish for

- **Lazy deletion (task 0).** Why not delete from the heap directly? `heapq` has
  no O(log n) arbitrary delete. So we leave stale prices and skip them on read.
  Be ready to discuss unbounded heap growth and how to bound it.
- **Priority (task 2).** Qty-down keeps queue position; qty-up or a price change
  loses it (re-queue at the back). State your rule and stay consistent.
- **Time priority within a level (task 7).** The aggregated `price -> qty` map
  throws away per-order arrival order. To fill the *oldest* order first you need
  a FIFO queue per level (e.g. `deque` of order_ids, or an arrival `seq` on each
  `Order`). Call this gap out even if you don't fully build it.
- **Invalid cancel (task 5).** Production feeds: usually log + ignore (you may be
  mid-recovery). Matching engine: reject loudly. Pick per context and say why.
- **Complexity.** best/mid/spread O(1) amortised; top_k O(L log L) on the level
  map; market order O(fills + stale pops). The dict→sorted swap (task 8) makes
  top_k and ordered iteration O(k) instead of resorting.
- **Decimal vs int / float.** Prices as ints (ticks) avoid float error. `mid`
  returns a float on purpose — flag the rounding caveat.

## Stretch (if they keep pushing)
- Per-order FIFO time priority + per-level `deque`; make market orders honour it.
- Self-trade prevention / crossed-book guard on add.
- `get_vwap` returning partial VWAP + filled qty instead of `None`.
- Iceberg / hidden quantity orders.
- O(1) bounded heap: re-heapify or switch structure when stale ratio > threshold.
