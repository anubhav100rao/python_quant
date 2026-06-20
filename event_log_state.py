"""
Reconstruct Current State from an Event Log (event sourcing).

Events (an append-only log):

    ADD    id value
    UPDATE id value
    DELETE id
    QUERY  id          (a read; not stored in the mutation log)

The current state is a *fold* over the log. Every follow-up is just a question
about *which slice* of the log you fold:

    - current state        : fold the whole log
    - snapshot at time T    : fold events with timestamp <= T
    - rollback to version V  : truncate the log at V and re-fold
    - replay from checkpoint : start from a materialised state, fold the tail
    - compaction            : rewrite the log to the smallest one that yields the
                              same current state

Data structures:
    - dict  -> materialised current state (id -> value)
    - list  -> the event log (source of truth)
    - set   -> deleted ids; here a delete simply removes the key, so absence is
               the tombstone. A separate set is only needed if you must remember
               deletions across compaction or forbid resurrection (see notes).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Hashable

Key = Hashable
Value = Any


class EventType(Enum):
    ADD = "ADD"
    UPDATE = "UPDATE"
    DELETE = "DELETE"


@dataclass(frozen=True, slots=True)
class Event:
    version: int          # 1-based position in the log
    timestamp: float      # logical or wall-clock time of the event
    type: EventType
    key: Key
    value: Value = None   # unused for DELETE


@dataclass(frozen=True, slots=True)
class Checkpoint:
    """A materialised state plus the log version it reflects. Replaying the log
    tail after `version` reproduces any later state without folding from zero."""

    version: int
    state: dict[Key, Value]


class EventStore:
    def __init__(self) -> None:
        self._log: list[Event] = []
        self._state: dict[Key, Value] = {}
        self._checkpoints: list[Checkpoint] = []  # kept sorted by version

    # ------------------------------------------------------------------ #
    # Commands (validated, appended, applied)
    # ------------------------------------------------------------------ #
    def add(self, key: Key, value: Value, timestamp: float = 0.0) -> Event:
        if key in self._state:
            raise ValueError(f"ADD failed: id {key!r} already exists")
        return self._append(EventType.ADD, key, value, timestamp)

    def update(self, key: Key, value: Value, timestamp: float = 0.0) -> Event:
        if key not in self._state:
            raise ValueError(f"UPDATE failed: id {key!r} does not exist")
        return self._append(EventType.UPDATE, key, value, timestamp)

    def delete(self, key: Key, timestamp: float = 0.0) -> Event:
        if key not in self._state:
            raise ValueError(f"DELETE failed: id {key!r} does not exist")
        return self._append(EventType.DELETE, key, None, timestamp)

    # ------------------------------------------------------------------ #
    # Reads
    # ------------------------------------------------------------------ #
    def query(self, key: Key) -> Value | None:
        return self._state.get(key)

    def state(self) -> dict[Key, Value]:
        return dict(self._state)

    def log(self) -> tuple[Event, ...]:
        return tuple(self._log)

    @property
    def version(self) -> int:
        return len(self._log)

    # ------------------------------------------------------------------ #
    # Follow-up: snapshot at timestamp T
    # ------------------------------------------------------------------ #
    def snapshot_at(self, timestamp: float) -> dict[Key, Value]:
        """State as of time T: fold every event with `timestamp <= T`, in log
        order. O(n); add a time index if you need it faster."""
        state: dict[Key, Value] = {}
        for event in self._log:
            if event.timestamp <= timestamp:
                self._apply(event, state)
        return state

    # ------------------------------------------------------------------ #
    # Follow-up: rollback
    # ------------------------------------------------------------------ #
    def rollback_to(self, version: int) -> None:
        """Discard everything after `version` and rebuild current state."""
        if not 0 <= version <= len(self._log):
            raise ValueError(f"cannot roll back to version {version}")
        del self._log[version:]
        self._checkpoints = [cp for cp in self._checkpoints if cp.version <= version]
        self._state = self._rebuild(version)

    def rollback(self, steps: int = 1) -> None:
        """Undo the last `steps` events."""
        self.rollback_to(max(0, len(self._log) - steps))

    # ------------------------------------------------------------------ #
    # Follow-up: checkpoint + replay
    # ------------------------------------------------------------------ #
    def checkpoint(self) -> Checkpoint:
        """Materialise the current state so later rebuilds can skip the prefix."""
        cp = Checkpoint(len(self._log), dict(self._state))
        self._checkpoints.append(cp)
        return cp

    def replay_from(self, checkpoint: Checkpoint) -> dict[Key, Value]:
        """Rebuild current state by folding only the log tail after a checkpoint."""
        if checkpoint.version > len(self._log):
            raise ValueError("checkpoint is ahead of the log")
        state = dict(checkpoint.state)
        for event in self._log[checkpoint.version:]:
            self._apply(event, state)
        self._state = state
        return self.state()

    # ------------------------------------------------------------------ #
    # Follow-up: compaction
    # ------------------------------------------------------------------ #
    def compact(self) -> None:
        """Rewrite the log to the smallest one producing the same current state:
        one ADD per surviving id, deleted ids dropped. This discards history, so
        snapshots before the compaction point are no longer reconstructable and
        existing checkpoints are invalidated."""
        latest_ts: dict[Key, float] = {}
        for event in self._log:
            latest_ts[event.key] = event.timestamp  # last write in log order wins

        # Deterministic order: by each surviving id's most recent timestamp, then key.
        survivors = sorted(self._state.items(), key=lambda kv: (latest_ts[kv[0]], repr(kv[0])))
        self._log = [
            Event(i + 1, latest_ts[key], EventType.ADD, key, value)
            for i, (key, value) in enumerate(survivors)
        ]
        self._checkpoints.clear()

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #
    def _append(self, type_: EventType, key: Key, value: Value, timestamp: float) -> Event:
        event = Event(len(self._log) + 1, timestamp, type_, key, value)
        self._log.append(event)
        self._apply(event, self._state)
        return event

    @staticmethod
    def _apply(event: Event, state: dict[Key, Value]) -> None:
        """The single fold step shared by every reconstruction path."""
        if event.type is EventType.DELETE:
            state.pop(event.key, None)
        else:  # ADD or UPDATE both set the value
            state[event.key] = event.value

    def _rebuild(self, target_version: int) -> dict[Key, Value]:
        """Materialise state at `target_version`, starting from the nearest
        checkpoint at or below it to avoid folding from zero."""
        base = Checkpoint(0, {})
        for cp in self._checkpoints:
            if base.version <= cp.version <= target_version:
                base = cp
        state = dict(base.state)
        for event in self._log[base.version:target_version]:
            self._apply(event, state)
        return state


def _parse_value(token: str) -> Value:
    """Best-effort: treat numeric tokens as ints, everything else as strings."""
    try:
        return int(token)
    except ValueError:
        return token


def execute_events(commands: list[str]) -> EventStore:
    """Run the textual command form. QUERY prints; timestamp = command index."""
    store = EventStore()
    for ts, line in enumerate(commands):
        parts = line.split()
        if not parts:
            continue
        action, key = parts[0], _parse_value(parts[1])
        try:
            if action == "ADD":
                store.add(key, _parse_value(parts[2]), timestamp=ts)
            elif action == "UPDATE":
                store.update(key, _parse_value(parts[2]), timestamp=ts)
            elif action == "DELETE":
                store.delete(key, timestamp=ts)
            elif action == "QUERY":
                print(f"QUERY {key} -> {store.query(key)}")
        except ValueError as exc:
            print(f"  rejected: {exc}")
    return store


if __name__ == "__main__":
    store = EventStore()
    store.add(1, "apple", timestamp=1)
    store.add(2, "banana", timestamp=2)
    store.update(1, "apricot", timestamp=3)
    cp = store.checkpoint()                 # checkpoint at version 3
    store.add(3, "cherry", timestamp=4)
    store.delete(2, timestamp=5)
    store.update(3, "cranberry", timestamp=6)

    print("Current state:", store.state())
    print("QUERY 1:", store.query(1))
    print("QUERY 2:", store.query(2), "(deleted)")

    print("\nSnapshot at T=3:", store.snapshot_at(3))   # before id 3 / the delete
    print("Snapshot at T=5:", store.snapshot_at(5))      # after delete of id 2

    print("\nReplay from checkpoint (version 3):", store.replay_from(cp))
    # replay_from rebuilds current state by folding the tail after the checkpoint,
    # so it lands back on the full current state:
    print("State after replay:", store.state())

    store.rollback_to(cp.version)                          # undo everything after cp
    print("\nAfter rollback to version 3:", store.state())

    store.add(3, "coconut", timestamp=7)                  # diverge from history
    store.delete(1, timestamp=8)
    print("After new events:", store.state())

    print("\nLog size before compaction:", store.version)
    store.compact()
    print("Log size after compaction: ", store.version)
    print("State preserved by compaction:", store.state())

    print("\n--- textual command form ---")
    execute_events([
        "ADD 1 100",
        "ADD 2 200",
        "UPDATE 1 150",
        "QUERY 1",
        "DELETE 2",
        "QUERY 2",
        "UPDATE 9 999",   # invalid: id 9 never added
    ])
