"""
feed_reconciliation_io.py
=========================

Production-scale I/O and partitioning layer on top of `feed_reconciliation`.

The core engine in `feed_reconciliation.py` is intentionally pure and in-memory.
This module adds the pieces you need to run it against real, large feeds:

  * Streaming readers (CSV / JSONL) that yield `Message` objects lazily, so a
    feed file is never fully materialized in RAM.
  * `reconcile_external`: a symbol-partitioned, spill-to-disk driver that bounds
    peak memory to roughly one partition per feed - the approach for the
    "10 million rows" requirement when the data exceeds RAM.

Why partition by SYMBOL
-----------------------
Trades only ever match within the same (symbol, side), so a symbol is a fully
independent reconciliation unit. If we route every message for a symbol to the
same on-disk bucket - using the *same* hash on both feeds - then reconciling a
bucket needs only that bucket's data in memory. With K buckets, peak memory is
~1/K of a feed (plus K open file handles during the partition pass).

    feed file ──stream──► hash(symbol) % K ──► bucket_k.pkl   (O(1) memory)
    for each k:  load exch bucket k + intl bucket k ─► reconcile ─► merge
"""

from __future__ import annotations

import csv
import json
import os
import pickle
import tempfile
import zlib
from collections import defaultdict
from typing import Iterable, Iterator, Optional

from feed_reconciliation import (
    Message,
    MsgType,
    NormalizationStats,
    ReconResult,
    Side,
    Tolerance,
    normalize_feed,
    reconcile,
)


# ---------------------------------------------------------------------------
# Field (de)serialization helpers
# ---------------------------------------------------------------------------

# Canonical column order for CSV. Empty cells decode to None.
CSV_FIELDS = ("feed", "seq", "msg_type", "symbol", "side",
              "price", "qty", "timestamp", "msg_id", "ref_id")


def _opt_float(s: Optional[str]) -> Optional[float]:
    return float(s) if s not in (None, "") else None


def _opt_str(s: Optional[str]) -> Optional[str]:
    return s if s not in (None, "") else None


def _opt_side(s: Optional[str]) -> Optional[Side]:
    return Side(s) if s not in (None, "") else None


def _message_from_mapping(row: dict) -> Message:
    """Build a Message from a dict of string-ish fields (CSV row or JSON obj)."""
    return Message(
        feed=str(row["feed"]),
        seq=int(row["seq"]),
        msg_type=MsgType(row["msg_type"]),
        symbol=str(row["symbol"]),
        side=_opt_side(row.get("side")),
        price=_opt_float(row.get("price")),
        qty=_opt_float(row.get("qty")),
        timestamp=_opt_float(row.get("timestamp")),
        msg_id=_opt_str(row.get("msg_id")),
        ref_id=_opt_str(row.get("ref_id")),
    )


def _message_to_row(m: Message) -> dict:
    """Flatten a Message to a dict of CSV-friendly strings (None -> "")."""
    def s(v) -> str:
        return "" if v is None else str(v)
    return {
        "feed": m.feed,
        "seq": m.seq,
        "msg_type": m.msg_type.value,
        "symbol": m.symbol,
        "side": "" if m.side is None else m.side.value,
        "price": s(m.price),
        "qty": s(m.qty),
        "timestamp": s(m.timestamp),
        "msg_id": s(m.msg_id),
        "ref_id": s(m.ref_id),
    }


# ---------------------------------------------------------------------------
# Streaming readers / writers
# ---------------------------------------------------------------------------

def read_csv(path: str) -> Iterator[Message]:
    """Lazily yield Messages from a CSV file with a `CSV_FIELDS` header."""
    with open(path, newline="") as fh:
        for row in csv.DictReader(fh):
            yield _message_from_mapping(row)


def write_csv(messages: Iterable[Message], path: str) -> None:
    """Write Messages to a CSV file (useful for fixtures / round-tripping)."""
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for m in messages:
            writer.writerow(_message_to_row(m))


def read_jsonl(path: str) -> Iterator[Message]:
    """Lazily yield Messages from a JSON-lines file (one JSON object per line)."""
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield _message_from_mapping(json.loads(line))


def write_jsonl(messages: Iterable[Message], path: str) -> None:
    with open(path, "w") as fh:
        for m in messages:
            fh.write(json.dumps(_message_to_row(m)) + "\n")


# ---------------------------------------------------------------------------
# On-disk symbol partitioning (spill to disk)
# ---------------------------------------------------------------------------

def _bucket_of(symbol: str, n_buckets: int) -> int:
    """
    Stable, process-independent bucket index for a symbol.

    crc32 is used rather than the builtin hash() because hash() is randomized
    per-process for strings - we need the SAME symbol to land in the SAME bucket
    across both feeds and across runs.
    """
    return zlib.crc32(symbol.encode("utf-8")) % n_buckets


def _partition_to_disk(messages: Iterable[Message], n_buckets: int,
                       directory: str, label: str) -> list[str]:
    """
    Stream messages into `n_buckets` pickle files keyed by hash(symbol).

    Memory is O(n_buckets) (the open file handles), independent of feed size.
    Returns the list of bucket file paths (index == bucket id).
    """
    paths = [os.path.join(directory, f"{label}_bucket_{b}.pkl")
             for b in range(n_buckets)]
    handles = [open(p, "wb") for p in paths]
    try:
        for m in messages:
            pickle.dump(m, handles[_bucket_of(m.symbol, n_buckets)],
                        protocol=pickle.HIGHEST_PROTOCOL)
    finally:
        for h in handles:
            h.close()
    return paths


def _iter_pickled(path: str) -> Iterator[Message]:
    """Yield every pickled Message from a bucket file until EOF."""
    with open(path, "rb") as fh:
        while True:
            try:
                yield pickle.load(fh)
            except EOFError:
                return


def reconcile_external(exch_messages: Iterable[Message],
                       intl_messages: Iterable[Message],
                       tol: Tolerance,
                       n_buckets: int = 64,
                       tmpdir: Optional[str] = None) -> ReconResult:
    """
    Memory-bounded reconciliation for feeds too large to hold in RAM.

    Both feeds are streamed to `n_buckets` on-disk buckets keyed by the same
    symbol hash. Each bucket pair is then loaded, grouped by symbol, and
    reconciled symbol-by-symbol; results are merged. Peak memory is ~one
    bucket per feed.

    The result is identical to `feed_reconciliation.reconcile_feeds` for the
    same input (partitioning only changes *when* data is in memory, never which
    trades can match - matching is confined to a symbol either way).
    """
    cleanup = tmpdir is None
    directory = tmpdir or tempfile.mkdtemp(prefix="recon_")

    merged = ReconResult(exch_stats=NormalizationStats(),
                         intl_stats=NormalizationStats())
    try:
        exch_paths = _partition_to_disk(exch_messages, n_buckets, directory, "exch")
        intl_paths = _partition_to_disk(intl_messages, n_buckets, directory, "intl")

        for b in range(n_buckets):
            # Group this bucket's messages by symbol (bucket is ~1/K of a feed).
            exch_by_symbol: dict[str, list[Message]] = defaultdict(list)
            intl_by_symbol: dict[str, list[Message]] = defaultdict(list)
            for m in _iter_pickled(exch_paths[b]):
                exch_by_symbol[m.symbol].append(m)
            for m in _iter_pickled(intl_paths[b]):
                intl_by_symbol[m.symbol].append(m)

            for symbol in set(exch_by_symbol) | set(intl_by_symbol):
                e_trades, e_stats = normalize_feed(exch_by_symbol.get(symbol, []))
                i_trades, i_stats = normalize_feed(intl_by_symbol.get(symbol, []))
                part = reconcile(e_trades, i_trades, tol)

                merged.matched.extend(part.matched)
                merged.unmatched_exch.extend(part.unmatched_exch)
                merged.unmatched_intl.extend(part.unmatched_intl)
                _accumulate_stats(merged.exch_stats, e_stats)
                _accumulate_stats(merged.intl_stats, i_stats)
    finally:
        if cleanup:
            _rmtree_quiet(directory)

    return merged


def _accumulate_stats(acc: NormalizationStats, part: NormalizationStats) -> None:
    acc.raw_messages += part.raw_messages
    acc.duplicates_dropped += part.duplicates_dropped
    acc.corrections_applied += part.corrections_applied
    acc.cancels_applied += part.cancels_applied
    acc.orphan_amendments += part.orphan_amendments
    acc.live_trades += part.live_trades


def _rmtree_quiet(directory: str) -> None:
    """Remove the temp directory and its bucket files, ignoring stragglers."""
    try:
        for name in os.listdir(directory):
            try:
                os.remove(os.path.join(directory, name))
            except OSError:
                pass
        os.rmdir(directory)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Convenience: reconcile straight from files
# ---------------------------------------------------------------------------

def reconcile_files(exch_path: str, intl_path: str, tol: Tolerance,
                    fmt: str = "csv", n_buckets: int = 64) -> ReconResult:
    """
    Reconcile two feed files end-to-end using the memory-bounded path.

    `fmt` is "csv" or "jsonl". Readers are streaming, and the readers are
    re-opened internally per partition pass, so nothing larger than one bucket
    is resident at a time.
    """
    reader = {"csv": read_csv, "jsonl": read_jsonl}[fmt]
    # Each call to reader() returns a fresh streaming iterator over the file,
    # so the two partition passes inside reconcile_external each get their own.
    return reconcile_external(reader(exch_path), reader(intl_path),
                              tol, n_buckets=n_buckets)


if __name__ == "__main__":
    # Tiny smoke test: write the engine's demo feeds to CSV, reconcile via the
    # external path, and print the report. (Full coverage lives in the pytest
    # suite: test_feed_reconciliation.py)
    from feed_reconciliation import render_report

    B, S = Side.BUY, Side.SELL
    exch = [
        Message("EXCH", 1, MsgType.TRADE, "AAPL", B, 150.00, 100, 1000.0, msg_id="E1"),
        Message("EXCH", 2, MsgType.TRADE, "AAPL", S, 150.05, 50, 1001.0, msg_id="E2"),
        Message("EXCH", 4, MsgType.CORRECTION, "AAPL", qty=120, msg_id="E1c", ref_id="E1"),
        Message("EXCH", 3, MsgType.TRADE, "MSFT", B, 300.00, 200, 1002.0, msg_id="E3"),
        Message("EXCH", 6, MsgType.CANCEL, "AAPL", ref_id="E2", msg_id="E2x"),
    ]
    intl = [
        Message("INTL", 10, MsgType.TRADE, "AAPL", B, 150.00, 120, 1000.3),
        Message("INTL", 11, MsgType.TRADE, "MSFT", B, 300.00, 200, 1002.4),
    ]
    tol = Tolerance(price_tol=0.02, qty_tol=0.0, time_tol=1.0)

    with tempfile.TemporaryDirectory() as d:
        ep = os.path.join(d, "exch.csv")
        ip = os.path.join(d, "intl.csv")
        write_csv(exch, ep)
        write_csv(intl, ip)
        result = reconcile_files(ep, ip, tol, fmt="csv", n_buckets=8)
        print(render_report(result, tol))
