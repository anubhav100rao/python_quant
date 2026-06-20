"""
Market Data Subscription Manager (publish/subscribe LLD).

    subscribe(client_id, symbol)
    unsubscribe(client_id, symbol)
    publish(symbol, event)

The split of responsibilities:
    - SubscriptionManager : the routing table. Who is subscribed to what, and
                            given a published symbol, which clients should receive
                            it (exact + wildcard matches). Pure bookkeeping.
    - Client              : one consumer, with a *bounded* inbox and a policy for
                            what to do when that inbox overflows (backpressure).
    - MarketDataPublisher : the front door. Owns the snapshot cache, stamps each
                            event with a sequence number, asks the manager who the
                            recipients are, and delivers to each — evicting clients
                            that overflow under a DISCONNECT policy.

Concurrency note: this implementation is single-threaded and synchronous so the
behaviour is deterministic and testable. In a real feed handler each Client's
queue would be drained by its own thread / async task / socket writer; the
publisher thread only *enqueues*. That is exactly why the queue is bounded — see
the backpressure discussion on Client.

Timestamps are int nanoseconds since epoch (time.time_ns()) — exact and safely
comparable, unlike float seconds, which lose sub-microsecond precision at today's
epoch magnitude.

Follow-ups:
    - wildcard subscriptions : SubscriptionManager handles glob patterns (*, ?, []).
    - backpressure           : Client has a bounded queue + OverflowPolicy.
    - slow consumers         : a consumer that never drains either drops messages
                               or is disconnected, per its policy — it can never
                               block the publisher or balloon memory.
    - snapshot on subscribe  : the publisher caches the last event per symbol and
                               replays it to a new subscriber immediately.
"""

from __future__ import annotations

import fnmatch
import itertools
import time
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

ClientId = str
Symbol = str
Topic = str  # an exact symbol OR a wildcard pattern


# =========================================================================== #
# Events
# =========================================================================== #
@dataclass(frozen=True, slots=True)
class MarketDataEvent:
    symbol: Symbol
    payload: Any
    sequence: int               # global publish order (monotonic)
    timestamp_ns: int           # int ns since epoch — exact, safe to compare
    is_snapshot: bool = False   # True when replayed to a brand-new subscriber


# =========================================================================== #
# Backpressure policy
# =========================================================================== #
class OverflowPolicy(Enum):
    """What a Client does when its bounded inbox is full on delivery."""
    DROP_OLDEST = "DROP_OLDEST"  # evict the stalest message, keep the newest
    DROP_NEWEST = "DROP_NEWEST"  # reject the incoming message, keep the backlog
    DISCONNECT = "DISCONNECT"    # kick the client (typical for market data feeds)


class DeliveryResult(Enum):
    ENQUEUED = "ENQUEUED"        # accepted (possibly after dropping an old one)
    DROPPED = "DROPPED"          # incoming message rejected, client still alive
    DISCONNECTED = "DISCONNECTED"  # client breached its policy and must be removed


# =========================================================================== #
# Client (a consumer with a bounded inbox)
# =========================================================================== #
@dataclass(slots=True)
class Client:
    """One subscriber. The inbox is bounded: a publisher must never be forced to
    wait on, or allocate unboundedly for, a slow consumer. When the inbox is full
    the OverflowPolicy decides who loses — the message or the client."""

    client_id: ClientId
    max_queue_size: int = 1_000
    overflow_policy: OverflowPolicy = OverflowPolicy.DROP_OLDEST
    inbox: deque[MarketDataEvent] = field(default_factory=deque)
    connected: bool = True
    # Observability — slow-consumer problems are invisible without these.
    enqueued_count: int = 0
    dropped_count: int = 0

    def deliver(self, event: MarketDataEvent) -> DeliveryResult:
        """Called by the publisher. Does NOT block; applies the overflow policy."""
        if not self.connected:
            return DeliveryResult.DISCONNECTED

        if len(self.inbox) >= self.max_queue_size:
            if self.overflow_policy is OverflowPolicy.DROP_NEWEST:
                self.dropped_count += 1
                return DeliveryResult.DROPPED
            if self.overflow_policy is OverflowPolicy.DISCONNECT:
                self.connected = False
                return DeliveryResult.DISCONNECTED
            # DROP_OLDEST: make room by evicting the stalest message.
            self.inbox.popleft()
            self.dropped_count += 1

        self.inbox.append(event)
        self.enqueued_count += 1
        return DeliveryResult.ENQUEUED

    def consume(self, max_messages: int | None = None) -> list[MarketDataEvent]:
        """Simulates the client reading its inbox (the real consumer side)."""
        out: list[MarketDataEvent] = []
        while self.inbox and (max_messages is None or len(out) < max_messages):
            out.append(self.inbox.popleft())
        return out

    @property
    def backlog(self) -> int:
        return len(self.inbox)


# =========================================================================== #
# Subscription manager (the routing table)
# =========================================================================== #
class SubscriptionManager:
    """Maps symbols <-> clients. Exact subscriptions are indexed for O(1) lookup;
    wildcard subscriptions are matched by scanning the (usually small) set of
    patterns on each publish."""

    def __init__(self) -> None:
        self._exact: dict[Symbol, set[ClientId]] = {}
        self._wildcards: dict[Topic, set[ClientId]] = {}
        # Reverse index so we can clean up everything a client subscribed to.
        self._by_client: dict[ClientId, set[Topic]] = {}

    @staticmethod
    def is_wildcard(topic: Topic) -> bool:
        return any(ch in topic for ch in "*?[")

    def subscribe(self, client_id: ClientId, topic: Topic) -> bool:
        """Register a subscription. Returns True only if it was newly added, so
        the caller can avoid re-sending a snapshot on a duplicate subscribe."""
        table = self._wildcards if self.is_wildcard(topic) else self._exact
        clients = table.setdefault(topic, set())
        is_new = client_id not in clients
        clients.add(client_id)
        self._by_client.setdefault(client_id, set()).add(topic)
        return is_new

    def unsubscribe(self, client_id: ClientId, topic: Topic) -> None:
        table = self._wildcards if self.is_wildcard(topic) else self._exact
        clients = table.get(topic)
        if clients:
            clients.discard(client_id)
            if not clients:
                del table[topic]
        subs = self._by_client.get(client_id)
        if subs:
            subs.discard(topic)
            if not subs:
                del self._by_client[client_id]

    def unsubscribe_all(self, client_id: ClientId) -> None:
        """Remove every subscription for a client (used when it disconnects)."""
        for topic in list(self._by_client.get(client_id, ())):
            self.unsubscribe(client_id, topic)

    def subscribers(self, symbol: Symbol) -> set[ClientId]:
        """All clients that should receive an event for `symbol`: exact matches
        plus every wildcard pattern that matches it."""
        result = set(self._exact.get(symbol, ()))
        for pattern, clients in self._wildcards.items():
            if fnmatch.fnmatchcase(symbol, pattern):
                result |= clients
        return result

    def matching_topics(self, client_id: ClientId, symbol: Symbol) -> bool:
        """Whether a given client is subscribed to a given symbol (exact or glob)."""
        return client_id in self.subscribers(symbol)


# =========================================================================== #
# Publisher (front door + snapshot cache)
# =========================================================================== #
class MarketDataPublisher:
    def __init__(self, manager: SubscriptionManager | None = None) -> None:
        self._manager = manager or SubscriptionManager()
        self._clients: dict[ClientId, Client] = {}
        self._snapshots: dict[Symbol, MarketDataEvent] = {}  # last event per symbol
        self._sequence = itertools.count(1)

    # -- client lifecycle ----------------------------------------------- #
    def register_client(self, client: Client) -> None:
        self._clients[client.client_id] = client

    def _disconnect(self, client_id: ClientId) -> None:
        """Tear a client down completely: drop its routes and registry entry."""
        self._manager.unsubscribe_all(client_id)
        client = self._clients.pop(client_id, None)
        if client is not None:
            client.connected = False

    # -- subscribe / unsubscribe ---------------------------------------- #
    def subscribe(self, client_id: ClientId, topic: Topic) -> None:
        if client_id not in self._clients:
            raise KeyError(f"unknown client {client_id!r}; register_client first")
        # Only replay a snapshot when the subscription is genuinely new — a
        # duplicate subscribe must not double-deliver current state.
        if self._manager.subscribe(client_id, topic):
            self._send_snapshots(client_id, topic)

    def unsubscribe(self, client_id: ClientId, topic: Topic) -> None:
        self._manager.unsubscribe(client_id, topic)

    def _send_snapshots(self, client_id: ClientId, topic: Topic) -> None:
        """Snapshot-on-subscribe: immediately replay the last known event(s) so
        the new subscriber starts with current state, not a blank slate before
        the next tick. For a wildcard, replay every cached symbol it matches."""
        client = self._clients[client_id]
        if SubscriptionManager.is_wildcard(topic):
            cached = [
                evt for sym, evt in self._snapshots.items()
                if fnmatch.fnmatchcase(sym, topic)
            ]
        else:
            evt = self._snapshots.get(topic)
            cached = [evt] if evt is not None else []

        for evt in cached:
            snapshot = MarketDataEvent(
                symbol=evt.symbol, payload=evt.payload, sequence=evt.sequence,
                timestamp_ns=evt.timestamp_ns, is_snapshot=True,
            )
            if client.deliver(snapshot) is DeliveryResult.DISCONNECTED:
                self._disconnect(client_id)
                return

    # -- publish --------------------------------------------------------- #
    def publish(self, symbol: Symbol, payload: Any) -> int:
        """Stamp, cache, and fan out an event. Returns the number of clients it
        was enqueued to (snapshots/drops not counted)."""
        event = MarketDataEvent(
            symbol=symbol,
            payload=payload,
            sequence=next(self._sequence),
            timestamp_ns=time.time_ns(),
        )
        self._snapshots[symbol] = event  # update the snapshot cache (last value wins)

        delivered = 0
        # Iterate over a snapshot of the recipient set: delivery may disconnect a
        # client, which mutates the manager's tables.
        for client_id in list(self._manager.subscribers(symbol)):
            client = self._clients.get(client_id)
            if client is None:
                continue
            result = client.deliver(event)
            if result is DeliveryResult.ENQUEUED:
                delivered += 1
            elif result is DeliveryResult.DISCONNECTED:
                self._disconnect(client_id)
        return delivered

    # -- introspection --------------------------------------------------- #
    def client(self, client_id: ClientId) -> Client | None:
        return self._clients.get(client_id)

    def snapshot(self, symbol: Symbol) -> MarketDataEvent | None:
        return self._snapshots.get(symbol)


# =========================================================================== #
# Demo
# =========================================================================== #
if __name__ == "__main__":
    pub = MarketDataPublisher()

    # A value already on the tape before anyone subscribes -> goes to the cache.
    pub.publish("AAPL", {"price": 150.0})

    # Fast client: large inbox, drains regularly.
    fast = Client("fast", max_queue_size=100, overflow_policy=OverflowPolicy.DROP_OLDEST)
    # Slow client: tiny inbox, never drains -> drops oldest under load.
    slow = Client("slow", max_queue_size=2, overflow_policy=OverflowPolicy.DROP_OLDEST)
    # Strict client: tiny inbox, gets disconnected if it falls behind.
    strict = Client("strict", max_queue_size=2, overflow_policy=OverflowPolicy.DISCONNECT)
    for c in (fast, slow, strict):
        pub.register_client(c)

    print("=== snapshot on subscribe ===")
    pub.subscribe("fast", "AAPL")
    print("  fast inbox after subscribe:", [(e.payload, e.is_snapshot) for e in fast.inbox])
    #   -> the cached AAPL snapshot is delivered immediately

    print("\n=== wildcard subscriptions ===")
    pub.subscribe("fast", "MS*")       # fast also wants anything starting MS
    pub.subscribe("slow", "AAPL")
    pub.subscribe("strict", "AAPL")
    pub.subscribe("slow", "AAPL")      # idempotent
    n = pub.publish("MSFT", {"price": 300.0})
    print("  MSFT delivered to", n, "client(s) (fast via MS* wildcard)")

    print("\n=== backpressure / slow consumer ===")
    fast.consume()  # fast keeps up
    for i in range(5):                  # flood AAPL; slow & strict have capacity 2
        pub.publish("AAPL", {"price": 150.0 + i})
    print("  slow:   backlog", slow.backlog, "dropped", slow.dropped_count,
          "connected", slow.connected)
    print("  strict: connected", strict.connected,
          "(disconnected once it overflowed)")
    print("  strict still registered?", pub.client("strict") is not None)

    print("\n=== stats ===")
    for cid in ("fast", "slow", "strict"):
        c = pub.client(cid)
        if c is None:
            print(f"  {cid}: removed")
        else:
            print(f"  {cid}: enqueued={c.enqueued_count} dropped={c.dropped_count} "
                  f"backlog={c.backlog}")
