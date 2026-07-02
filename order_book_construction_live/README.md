# Order Book Reconstruction — Live Practice

Interview-style practice for the **IMC Quantitative Python Developer** real-life
problem-solving round (HackerRank). You're handed a partial order book; the
"interviewer" (TASKS.md) escalates from a bug fix to features to feed-handling.

## Layout
```
order_book.py        # the partial book class — bug + 8 stubbed methods to fill
feed.py              # task 9: snapshot + incremental sequencing layer
tests/test_order_book.py   # drives tasks 0–7
tests/test_feed.py         # drives task 9
TASKS.md             # the escalation ladder + talking points (READ THIS)
```

## How to practice
1. Open `TASKS.md`. Don't read ahead — treat each row as a fresh ask.
2. Implement the next TODO in `order_book.py`, then run its test group:
   ```bash
   cd ~/development/python_quant/order_book_construction_live
   ~/python_venv/bin/python -m pytest tests/ -k task0    # then task1, task2, ...
   ~/python_venv/bin/python -m pytest tests/             # full suite
   ```
3. Say your reasoning out loud (priority, complexity, edge cases) — that's half
   the grade. Talking points are at the bottom of `TASKS.md`.
4. Quick manual sanity check: `~/python_venv/bin/python order_book.py`.

## Rules of the game
- **Don't edit the tests** to pass them. If you disagree with an expected value,
  argue it (that's a legit interview move) — but implement to spec first.
- The starter intentionally uses `heapq` + lazy deletion, the classic pitfall.
  `_clean_top` (task 0) is the keystone — every read method leans on it.
- `order_id`s are strings, prices/qtys are positive ints (ticks).

## Search `order_book.py` / `feed.py` for `TODO(taskN)` to find each next step.
