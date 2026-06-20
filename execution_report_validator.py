"""
Execution Report Validator.

Validates a stream of execution reports of the form:

    seq_num, order_id, status

against four classes of anomaly:

    - duplicate messages          (a seq_num seen more than once / replays)
    - missing messages            (a gap in the seq_num stream that never fills)
    - out-of-order messages       (a seq_num arriving ahead of expected)
    - invalid state transitions   (per-order status machine violations, e.g.
                                    NEW -> PARTIALLY_FILLED -> FILLED is valid,
                                    FILLED -> CANCELLED is invalid)

Design (matches the "what they test" checklist):
    - set  -> seen sequence numbers (O(1) duplicate detection)
    - dict -> current state per order_id (the state machine)
    - heap -> buffer for out-of-order messages until the gap ahead of them fills

Follow-ups handled:
    - out-of-order within a time window : buffered messages wait up to `window`
      seconds for the gap to fill before the gap is declared MISSING.
    - replays                          : duplicates are detected via `seen`.
    - gap recovery                     : a MISSING message that arrives late is
      reported as RECOVERED rather than as a spurious duplicate.
    - anomalies output in order        : `anomalies()` returns them sorted by the
      seq_num they concern, with a stable tiebreak on detection order.
"""

from __future__ import annotations

import heapq
import itertools
from dataclasses import dataclass, field
from enum import Enum


class Status(str, Enum):
    NEW = "NEW"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"


# State machine for a single order. The key is the *current* state (None means
# the order has not been seen yet); the value is the set of states it may move
# to. FILLED / CANCELLED / REJECTED are terminal (empty target set).
VALID_TRANSITIONS: dict[Status | None, frozenset[Status]] = {
    None: frozenset({Status.NEW, Status.REJECTED}),
    Status.NEW: frozenset(
        {Status.PARTIALLY_FILLED, Status.FILLED, Status.CANCELLED, Status.REJECTED}
    ),
    Status.PARTIALLY_FILLED: frozenset(
        {Status.PARTIALLY_FILLED, Status.FILLED, Status.CANCELLED}
    ),
    Status.FILLED: frozenset(),
    Status.CANCELLED: frozenset(),
    Status.REJECTED: frozenset(),
}


class AnomalyType(str, Enum):
    DUPLICATE = "DUPLICATE"
    MISSING = "MISSING"
    OUT_OF_ORDER = "OUT_OF_ORDER"
    INVALID_TRANSITION = "INVALID_TRANSITION"
    RECOVERED = "RECOVERED"  # a previously-MISSING message that arrived late


@dataclass(frozen=True, slots=True)
class ExecutionReport:
    seq_num: int
    order_id: str
    status: Status
    # Arrival timestamp (seconds). Drives the out-of-order time window; if your
    # feed has no clock, pass a monotonically increasing counter instead.
    timestamp: float = 0.0

    @classmethod
    def parse(cls, line: str, timestamp: float = 0.0) -> "ExecutionReport":
        """Parse a 'seq_num, order_id, status' line."""
        seq, order_id, status = (part.strip() for part in line.split(","))
        return cls(int(seq), order_id, Status(status), timestamp)


@dataclass(frozen=True, slots=True)
class Anomaly:
    type: AnomalyType
    seq_num: int
    order_id: str | None
    detail: str

    def __str__(self) -> str:
        who = f" order={self.order_id}" if self.order_id is not None else ""
        return f"[{self.type.value}] seq={self.seq_num}{who}: {self.detail}"


class ExecutionReportValidator:
    """Stream validator. Feed reports with :meth:`process`, then call
    :meth:`close` once the stream ends to flush any buffered messages."""

    def __init__(self, start_seq: int = 1, window: float = 5.0) -> None:
        self._expected = start_seq          # next seq_num we want to process
        self._window = window               # seconds to wait for a gap to fill
        self._seen: set[int] = set()        # every seq_num accepted so far
        self._missing: set[int] = set()     # gaps already declared MISSING
        self._order_state: dict[str, Status] = {}
        # Min-heap of (seq_num, arrival_ts, report) for messages that arrived
        # ahead of `_expected` and are waiting for the gap before them to fill.
        self._buffer: list[tuple[int, float, ExecutionReport]] = []
        self._anomalies: list[Anomaly] = []
        self._detect_seq = itertools.count()  # stable tiebreak for ordering
        self._order: list[tuple[int, int, Anomaly]] = []  # (seq, detect, anomaly)

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    def process(self, report: ExecutionReport) -> None:
        """Ingest one report, in or out of order."""
        # 1) Time has advanced: give up on any gap that has waited too long.
        self._recover_timed_out_gaps(report.timestamp)

        seq = report.seq_num
        if seq in self._seen:
            self._record(AnomalyType.DUPLICATE, seq, report.order_id, "replayed message")
            return
        if seq in self._missing:
            # The gap we already declared MISSING has finally arrived.
            self._missing.discard(seq)
            self._seen.add(seq)
            self._record(
                AnomalyType.RECOVERED, seq, report.order_id,
                "late arrival of previously missing message",
            )
            return
        if seq < self._expected:
            # Below the watermark but neither seen nor missing — stale replay.
            self._record(AnomalyType.DUPLICATE, seq, report.order_id, "stale message")
            return

        self._seen.add(seq)
        if seq == self._expected:
            self._apply(report)
            self._expected += 1
            self._drain_buffer()
        else:  # seq > expected: arrived early, buffer it
            heapq.heappush(self._buffer, (seq, report.timestamp, report))
            self._record(
                AnomalyType.OUT_OF_ORDER, seq, report.order_id,
                f"arrived before expected seq {self._expected}",
            )

    def close(self) -> None:
        """End of stream: flush the buffer, declaring any remaining gaps MISSING
        regardless of the time window."""
        while self._buffer:
            head_seq = self._buffer[0][0]
            self._declare_missing(self._expected, head_seq)
            self._expected = head_seq
            self._drain_buffer()

    def anomalies(self) -> list[Anomaly]:
        """All anomalies, ordered by the seq_num they concern (stable on the
        order they were detected)."""
        return [a for _, _, a in sorted(self._order, key=lambda t: (t[0], t[1]))]

    def order_state(self, order_id: str) -> Status | None:
        return self._order_state.get(order_id)

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #
    def _apply(self, report: ExecutionReport) -> None:
        """Advance the per-order state machine, flagging illegal transitions."""
        prior = self._order_state.get(report.order_id)
        if report.status in VALID_TRANSITIONS[prior]:
            self._order_state[report.order_id] = report.status
        else:
            frm = prior.value if prior is not None else "<none>"
            self._record(
                AnomalyType.INVALID_TRANSITION, report.seq_num, report.order_id,
                f"{frm} -> {report.status.value}",
            )

    def _drain_buffer(self) -> None:
        """Process any buffered messages that are now contiguous with expected."""
        while self._buffer and self._buffer[0][0] == self._expected:
            _, _, report = heapq.heappop(self._buffer)
            self._apply(report)
            self._expected += 1

    def _recover_timed_out_gaps(self, now: float) -> None:
        """If the message at the head of the buffer has waited longer than the
        window, declare the gap before it MISSING and advance past it."""
        while self._buffer:
            head_seq, head_ts, _ = self._buffer[0]
            if head_seq == self._expected:
                self._drain_buffer()
                continue
            if now - head_ts <= self._window:
                break  # still within the grace window; keep waiting
            self._declare_missing(self._expected, head_seq)
            self._expected = head_seq
            self._drain_buffer()

    def _declare_missing(self, start: int, stop: int) -> None:
        """Mark seq numbers in [start, stop) as MISSING (skipping ones we have
        already accounted for)."""
        for seq in range(start, stop):
            if seq not in self._seen and seq not in self._missing:
                self._missing.add(seq)
                self._record(AnomalyType.MISSING, seq, None, "gap never filled")

    def _record(
        self, type_: AnomalyType, seq: int, order_id: str | None, detail: str
    ) -> None:
        anomaly = Anomaly(type_, seq, order_id, detail)
        self._anomalies.append(anomaly)
        self._order.append((seq, next(self._detect_seq), anomaly))


def validate_stream(reports: list[ExecutionReport]) -> list[Anomaly]:
    """Convenience wrapper: validate a complete batch and return ordered anomalies."""
    validator = ExecutionReportValidator()
    for report in reports:
        validator.process(report)
    validator.close()
    return validator.anomalies()


if __name__ == "__main__":
    R = ExecutionReport
    S = Status
    # (seq, order, status, arrival_ts)
    stream = [
        R(1, "A", S.NEW, 0),
        R(2, "A", S.PARTIALLY_FILLED, 1),
        R(2, "A", S.PARTIALLY_FILLED, 1),   # duplicate / replay
        R(4, "B", S.NEW, 2),                # out-of-order (expected 3) -> buffered
        R(3, "A", S.FILLED, 3),             # fills the gap; buffer (4) then drains
        R(5, "A", S.CANCELLED, 4),          # invalid: FILLED -> CANCELLED
        R(7, "C", S.NEW, 10),               # out-of-order (expected 6) -> buffered
        R(8, "C", S.FILLED, 16),            # 6 waited > 5s -> MISSING; 7,8 drain
        R(6, "B", S.PARTIALLY_FILLED, 17),  # late arrival of the missing message
    ]

    validator = ExecutionReportValidator(start_seq=1, window=5.0)
    for rpt in stream:
        validator.process(rpt)
    validator.close()

    print("Anomalies (in sequence order):")
    for anomaly in validator.anomalies():
        print(f"  {anomaly}")

    print("\nFinal order states:")
    for oid in ("A", "B", "C"):
        print(f"  {oid}: {validator.order_state(oid)}")
