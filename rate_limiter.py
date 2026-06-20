"""
Sliding Window Rate Limiter.

    allow_request(user_id, timestamp) -> bool

Allow at most K requests per user within the last T seconds.

Three strategies, because the follow-ups walk through all of them — each trades
precision against memory:

    SlidingWindowLog     exact; stores every timestamp in the window.
                         memory O(K) per active user.
    SlidingWindowCounter approximate; two fixed-window counts blended by overlap.
                         memory O(1) per user — the usual production choice.
    TokenBucket          smooth refill, allows controlled bursts up to capacity.
                         memory O(1) per user.

Shared concerns:
    - Memory cleanup : each limiter purges its own per-user state when that user
                       has been idle longer than the window (call `cleanup`
                       periodically, or rely on the lazy per-request pruning).
    - Many users     : every allow_request is O(1) amortised; the counter and
                       token-bucket variants are also O(1) in space per user, so
                       they scale to large user populations.

Timestamps are assumed non-decreasing per user (a real request stream).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Hashable

User = Hashable


# --------------------------------------------------------------------------- #
# 1) Sliding window log — exact
# --------------------------------------------------------------------------- #
class SlidingWindowLog:
    """Keep the actual timestamps of in-window requests in a deque per user.
    Exact, but memory grows with the request rate (O(K) per active user)."""

    def __init__(self, max_requests: int, window: float) -> None:
        if max_requests <= 0 or window <= 0:
            raise ValueError("max_requests and window must be positive")
        self._k = max_requests
        self._t = window
        self._log: dict[User, deque[float]] = {}

    def allow_request(self, user_id: User, timestamp: float) -> bool:
        window = self._log.get(user_id)
        if window is None:
            window = self._log[user_id] = deque()

        cutoff = timestamp - self._t
        while window and window[0] <= cutoff:  # drop timestamps that aged out
            window.popleft()

        if len(window) < self._k:
            window.append(timestamp)
            return True
        return False

    def cleanup(self, now: float) -> int:
        """Drop users whose entire window has expired. Returns users removed."""
        cutoff = now - self._t
        stale = [u for u, w in self._log.items() if not w or w[-1] <= cutoff]
        for user in stale:
            del self._log[user]
        return len(stale)

    def __len__(self) -> int:
        return len(self._log)


# --------------------------------------------------------------------------- #
# 2) Sliding window counter — approximate, O(1) memory per user
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class _CounterState:
    window_id: int
    count: int
    prev_count: int


class SlidingWindowCounter:
    """Approximate a sliding window with two adjacent fixed windows: the current
    count plus a fraction of the previous window's count, weighted by how much of
    it still overlaps the sliding window. Smooths the hard boundary of a pure
    fixed window while using O(1) memory per user."""

    def __init__(self, max_requests: int, window: float) -> None:
        if max_requests <= 0 or window <= 0:
            raise ValueError("max_requests and window must be positive")
        self._k = max_requests
        self._t = window
        self._state: dict[User, _CounterState] = {}

    def allow_request(self, user_id: User, timestamp: float) -> bool:
        wid = int(timestamp // self._t)
        state = self._state.get(user_id)
        if state is None:
            state = self._state[user_id] = _CounterState(wid, 0, 0)

        if wid == state.window_id + 1:          # advanced one window
            state.prev_count, state.count, state.window_id = state.count, 0, wid
        elif wid > state.window_id:              # skipped >=1 idle window
            state.prev_count, state.count, state.window_id = 0, 0, wid

        elapsed = timestamp - wid * self._t      # how far into the current window
        overlap = (self._t - elapsed) / self._t  # fraction of prev window still in view
        estimated = state.prev_count * overlap + state.count
        if estimated < self._k:
            state.count += 1
            return True
        return False

    def cleanup(self, now: float) -> int:
        wid = int(now // self._t)
        stale = [u for u, s in self._state.items() if s.window_id < wid - 1]
        for user in stale:
            del self._state[user]
        return len(stale)

    def __len__(self) -> int:
        return len(self._state)


# --------------------------------------------------------------------------- #
# 3) Token bucket — smooth refill with bursts
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class _Bucket:
    tokens: float
    last_refill: float


class TokenBucket:
    """Each user gets a bucket of `capacity` tokens refilling at capacity/window
    per second. A request costs one token. Permits bursts up to capacity, then
    throttles to the steady refill rate. O(1) memory per user."""

    def __init__(self, capacity: int, window: float) -> None:
        if capacity <= 0 or window <= 0:
            raise ValueError("capacity and window must be positive")
        self._capacity = capacity
        self._rate = capacity / window  # tokens added per second
        self._buckets: dict[User, _Bucket] = {}

    def allow_request(self, user_id: User, timestamp: float) -> bool:
        bucket = self._buckets.get(user_id)
        if bucket is None:  # new users start with a full bucket
            bucket = self._buckets[user_id] = _Bucket(self._capacity, timestamp)

        # Refill for the elapsed time, capped at capacity.
        elapsed = timestamp - bucket.last_refill
        bucket.tokens = min(self._capacity, bucket.tokens + elapsed * self._rate)
        bucket.last_refill = timestamp

        if bucket.tokens >= 1:
            bucket.tokens -= 1
            return True
        return False

    def cleanup(self, now: float) -> int:
        """A fully-refilled, idle bucket is indistinguishable from a fresh one,
        so it can be dropped to reclaim memory."""
        window = self._capacity / self._rate
        stale = [
            u for u, b in self._buckets.items()
            if b.tokens >= self._capacity and now - b.last_refill >= window
        ]
        for user in stale:
            del self._buckets[user]
        return len(stale)

    def __len__(self) -> int:
        return len(self._buckets)


if __name__ == "__main__":
    # Allow at most 3 requests per 10 seconds.
    print("--- sliding window log (exact) ---")
    log = SlidingWindowLog(max_requests=3, window=10)
    for ts in (0, 1, 2, 3, 11):
        print(f"  t={ts:>2}: {'ALLOW' if log.allow_request('u', ts) else 'DENY '}")
    #   0,1,2 allowed; 3 denied (3 already in window); 11 allowed (0,1,2 aged out)

    print("\n--- sliding window counter (approximate) ---")
    counter = SlidingWindowCounter(max_requests=3, window=10)
    for ts in (0, 1, 2, 3, 11):
        print(f"  t={ts:>2}: {'ALLOW' if counter.allow_request('u', ts) else 'DENY '}")

    print("\n--- token bucket (burst then refill) ---")
    bucket = TokenBucket(capacity=3, window=10)  # refills 0.3 tokens/sec
    for ts in (0, 0, 0, 0, 4, 20):
        print(f"  t={ts:>2}: {'ALLOW' if bucket.allow_request('u', ts) else 'DENY '}")
    #   first 3 burst through; 4th denied; t=4 still denied (only ~1.2 refilled<1? ->
    #   actually 4s*0.3=1.2 tokens -> allowed); t=20 fully refilled -> allowed

    print("\n--- memory cleanup ---")
    rl = SlidingWindowLog(max_requests=2, window=5)
    for u in ("a", "b", "c"):
        rl.allow_request(u, 0)
    print("  users tracked:", len(rl))
    print("  purged after t=100:", rl.cleanup(100), "| users now:", len(rl))
