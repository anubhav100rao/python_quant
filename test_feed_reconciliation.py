"""
Pytest suite for feed_reconciliation + feed_reconciliation_io.

Organized one concern per test, mirroring the follow-up requirements:
duplicates, out-of-order, corrections, cancels, timestamp tolerance, missing
ids, fuzzy economic matching, breaks/verdict - plus parity checks proving the
partitioned and external (spill-to-disk) drivers agree with the in-memory core.
"""

import os

import pytest

from feed_reconciliation import (
    Message,
    MsgType,
    Side,
    Tolerance,
    normalize_feed,
    reconcile,
    reconcile_feeds,
    reconcile_partitioned,
)
from feed_reconciliation_io import (
    read_csv,
    reconcile_external,
    reconcile_files,
    write_csv,
    write_jsonl,
    read_jsonl,
)

B, S = Side.BUY, Side.SELL
TOL = Tolerance(price_tol=0.02, qty_tol=0.0, time_tol=1.0)


# ---------------------------------------------------------------------------
# Fixtures: the canonical worked example exercising every follow-up.
# ---------------------------------------------------------------------------

@pytest.fixture
def exch_feed():
    return [
        Message("EXCH", 1, MsgType.TRADE, "AAPL", B, 150.00, 100, 1000.0, msg_id="E1"),
        Message("EXCH", 1, MsgType.TRADE, "AAPL", B, 150.00, 100, 1000.0, msg_id="E1"),  # dup
        Message("EXCH", 2, MsgType.TRADE, "AAPL", S, 150.05, 50, 1001.0, msg_id="E2"),
        Message("EXCH", 4, MsgType.CORRECTION, "AAPL", qty=120, msg_id="E1c", ref_id="E1"),
        Message("EXCH", 3, MsgType.TRADE, "MSFT", B, 300.00, 200, 1002.0, msg_id="E3"),
        Message("EXCH", 5, MsgType.TRADE, "AAPL", B, 149.95, 75, 1004.0, msg_id="E4"),
        Message("EXCH", 6, MsgType.CANCEL, "AAPL", ref_id="E2", msg_id="E2x"),
    ]


@pytest.fixture
def intl_feed():
    return [
        Message("INTL", 11, MsgType.TRADE, "MSFT", B, 300.00, 200, 1002.4),
        Message("INTL", 10, MsgType.TRADE, "AAPL", B, 150.00, 120, 1000.3),
        Message("INTL", 11, MsgType.TRADE, "MSFT", B, 300.00, 200, 1002.4),  # dup (same seq)
        Message("INTL", 12, MsgType.TRADE, "AAPL", B, 149.96, 80, 1004.2),   # qty break
        Message("INTL", 13, MsgType.TRADE, "GOOG", S, 2800.00, 10, 1010.0),  # no counterpart
    ]


# ---------------------------------------------------------------------------
# Normalization: duplicates, ordering, corrections, cancels
# ---------------------------------------------------------------------------

def test_dedupe_drops_resends():
    msgs = [
        Message("EXCH", 1, MsgType.TRADE, "AAPL", B, 10.0, 1, 1.0, msg_id="A"),
        Message("EXCH", 1, MsgType.TRADE, "AAPL", B, 10.0, 1, 1.0, msg_id="A"),
    ]
    trades, stats = normalize_feed(msgs)
    assert stats.duplicates_dropped == 1
    assert len(trades) == 1


def test_dedupe_without_ids_uses_content():
    # No msg_id -> identical content incl. seq collapses, distinct seq survives.
    msgs = [
        Message("INTL", 5, MsgType.TRADE, "AAPL", B, 10.0, 1, 1.0),
        Message("INTL", 5, MsgType.TRADE, "AAPL", B, 10.0, 1, 1.0),  # true resend
        Message("INTL", 6, MsgType.TRADE, "AAPL", B, 10.0, 1, 1.0),  # distinct trade
    ]
    trades, stats = normalize_feed(msgs)
    assert stats.duplicates_dropped == 1
    assert len(trades) == 2


def test_out_of_order_seq_is_reordered():
    # Correction (seq 2) delivered before its trade (seq 1); must still apply.
    msgs = [
        Message("EXCH", 2, MsgType.CORRECTION, "AAPL", qty=5, msg_id="c", ref_id="T"),
        Message("EXCH", 1, MsgType.TRADE, "AAPL", B, 10.0, 1, 1.0, msg_id="T"),
    ]
    trades, stats = normalize_feed(msgs)
    assert stats.corrections_applied == 1
    assert len(trades) == 1
    assert trades[0].qty == 5
    assert trades[0].n_corrections == 1


def test_correction_only_changes_named_fields():
    msgs = [
        Message("EXCH", 1, MsgType.TRADE, "AAPL", B, 10.0, 1, 1.0, msg_id="T"),
        Message("EXCH", 2, MsgType.CORRECTION, "AAPL", qty=9, msg_id="c", ref_id="T"),
    ]
    trades, _ = normalize_feed(msgs)
    t = trades[0]
    assert t.qty == 9          # changed
    assert t.price == 10.0     # unchanged
    assert t.timestamp == 1.0  # unchanged (correction left it None)


def test_cancel_removes_trade():
    msgs = [
        Message("EXCH", 1, MsgType.TRADE, "AAPL", B, 10.0, 1, 1.0, msg_id="T"),
        Message("EXCH", 2, MsgType.CANCEL, "AAPL", ref_id="T", msg_id="x"),
    ]
    trades, stats = normalize_feed(msgs)
    assert stats.cancels_applied == 1
    assert trades == []


def test_orphan_amendment_counted_not_applied():
    msgs = [
        Message("EXCH", 1, MsgType.CANCEL, "AAPL", ref_id="missing", msg_id="x"),
        Message("EXCH", 2, MsgType.CORRECTION, "AAPL", qty=1, msg_id="c", ref_id="gone"),
    ]
    trades, stats = normalize_feed(msgs)
    assert trades == []
    assert stats.orphan_amendments == 2


def test_trade_missing_required_field_raises():
    msgs = [Message("EXCH", 1, MsgType.TRADE, "AAPL", B, None, 1, 1.0, msg_id="T")]
    with pytest.raises(ValueError):
        normalize_feed(msgs)


# ---------------------------------------------------------------------------
# Cross-feed matching: tolerance, missing ids, breaks
# ---------------------------------------------------------------------------

def test_price_match_within_tolerance():
    e, _ = normalize_feed([Message("EXCH", 1, MsgType.TRADE, "X", B, 100.00, 5, 1.0, msg_id="e")])
    i, _ = normalize_feed([Message("INTL", 1, MsgType.TRADE, "X", B, 100.01, 5, 1.2)])
    res = reconcile(e, i, TOL)
    assert len(res.matched) == 1
    assert not res.matched[0].is_exact      # matched, but with a price delta
    assert res.unmatched_exch == [] and res.unmatched_intl == []


def test_price_outside_tolerance_breaks():
    e, _ = normalize_feed([Message("EXCH", 1, MsgType.TRADE, "X", B, 100.00, 5, 1.0, msg_id="e")])
    i, _ = normalize_feed([Message("INTL", 1, MsgType.TRADE, "X", B, 100.50, 5, 1.0)])
    res = reconcile(e, i, TOL)
    assert res.matched == []
    assert len(res.unmatched_exch) == 1 and len(res.unmatched_intl) == 1


def test_side_must_match():
    e, _ = normalize_feed([Message("EXCH", 1, MsgType.TRADE, "X", B, 100.0, 5, 1.0, msg_id="e")])
    i, _ = normalize_feed([Message("INTL", 1, MsgType.TRADE, "X", S, 100.0, 5, 1.0)])
    res = reconcile(e, i, TOL)
    assert res.matched == []
    assert len(res.unmatched_exch) == 1 and len(res.unmatched_intl) == 1


def test_matching_ignores_ids():
    # Internal side has no ids at all; matching still works on economics.
    e, _ = normalize_feed([Message("EXCH", 1, MsgType.TRADE, "X", B, 50.0, 3, 1.0, msg_id="e1")])
    i, _ = normalize_feed([Message("INTL", 7, MsgType.TRADE, "X", B, 50.0, 3, 1.05)])
    res = reconcile(e, i, TOL)
    assert len(res.matched) == 1
    assert res.matched[0].intl.source_id == "seq:7"   # synthetic id, unused for matching


def test_nearest_match_is_preferred():
    # Two internal candidates; the exchange trade should claim the closer one.
    e, _ = normalize_feed([Message("EXCH", 1, MsgType.TRADE, "X", B, 100.00, 5, 10.0, msg_id="e")])
    i, _ = normalize_feed([
        Message("INTL", 1, MsgType.TRADE, "X", B, 100.00, 5, 10.9),  # far in time
        Message("INTL", 2, MsgType.TRADE, "X", B, 100.00, 5, 10.05),  # near in time
    ])
    res = reconcile(e, i, TOL)
    assert len(res.matched) == 1
    assert res.matched[0].intl.timestamp == 10.05
    assert len(res.unmatched_intl) == 1


# ---------------------------------------------------------------------------
# End-to-end verdict on the worked example
# ---------------------------------------------------------------------------

def test_worked_example_verdict(exch_feed, intl_feed):
    res = reconcile_feeds(exch_feed, intl_feed, TOL)
    assert res.exch_stats.live_trades == 3
    assert res.intl_stats.live_trades == 4
    assert len(res.matched) == 2
    assert res.tolerance_matches == 2        # both matched pairs have time drift
    assert len(res.unmatched_exch) == 1
    assert len(res.unmatched_intl) == 2
    assert res.verdict == "NOT EQUIVALENT"


def test_clean_feeds_are_equivalent():
    exch = [Message("EXCH", 1, MsgType.TRADE, "X", B, 10.0, 1, 1.0, msg_id="e")]
    intl = [Message("INTL", 1, MsgType.TRADE, "X", B, 10.0, 1, 1.0)]
    res = reconcile_feeds(exch, intl, TOL)
    assert res.is_equivalent
    assert res.verdict == "EQUIVALENT (exact)"


def test_equivalent_within_tolerance():
    exch = [Message("EXCH", 1, MsgType.TRADE, "X", B, 10.00, 1, 1.0, msg_id="e")]
    intl = [Message("INTL", 1, MsgType.TRADE, "X", B, 10.01, 1, 1.3)]
    res = reconcile_feeds(exch, intl, TOL)
    assert res.is_equivalent
    assert res.verdict == "EQUIVALENT (within tolerance)"


# ---------------------------------------------------------------------------
# Driver parity: partitioned (in-memory) and external (spill-to-disk)
# ---------------------------------------------------------------------------

def _summarize(res):
    return (res.verdict, len(res.matched),
            len(res.unmatched_exch), len(res.unmatched_intl))


def test_partitioned_matches_in_memory(exch_feed, intl_feed):
    base = reconcile_feeds(exch_feed, intl_feed, TOL)
    part = reconcile_partitioned(exch_feed, intl_feed, TOL)
    assert _summarize(part) == _summarize(base)


def test_external_matches_in_memory(exch_feed, intl_feed):
    base = reconcile_feeds(exch_feed, intl_feed, TOL)
    ext = reconcile_external(exch_feed, intl_feed, TOL, n_buckets=8)
    assert _summarize(ext) == _summarize(base)
    # External path cleans up its temp dir by default (no leak).


def test_external_stats_match_in_memory(exch_feed, intl_feed):
    base = reconcile_feeds(exch_feed, intl_feed, TOL)
    ext = reconcile_external(exch_feed, intl_feed, TOL, n_buckets=4)
    assert ext.exch_stats.live_trades == base.exch_stats.live_trades
    assert ext.intl_stats.live_trades == base.intl_stats.live_trades
    assert ext.exch_stats.duplicates_dropped == base.exch_stats.duplicates_dropped


# ---------------------------------------------------------------------------
# File I/O round-trips
# ---------------------------------------------------------------------------

def test_csv_roundtrip_preserves_messages(exch_feed, tmp_path):
    path = os.path.join(tmp_path, "exch.csv")
    write_csv(exch_feed, path)
    loaded = list(read_csv(path))
    assert loaded == exch_feed       # Message is a dataclass -> value equality


def test_jsonl_roundtrip_preserves_messages(intl_feed, tmp_path):
    path = os.path.join(tmp_path, "intl.jsonl")
    write_jsonl(intl_feed, path)
    loaded = list(read_jsonl(path))
    assert loaded == intl_feed


def test_reconcile_files_csv(exch_feed, intl_feed, tmp_path):
    ep = os.path.join(tmp_path, "exch.csv")
    ip = os.path.join(tmp_path, "intl.csv")
    write_csv(exch_feed, ep)
    write_csv(intl_feed, ip)
    base = reconcile_feeds(exch_feed, intl_feed, TOL)
    fromfile = reconcile_files(ep, ip, TOL, fmt="csv", n_buckets=8)
    assert _summarize(fromfile) == _summarize(base)


def test_reconcile_files_jsonl(exch_feed, intl_feed, tmp_path):
    ep = os.path.join(tmp_path, "exch.jsonl")
    ip = os.path.join(tmp_path, "intl.jsonl")
    write_jsonl(exch_feed, ep)
    write_jsonl(intl_feed, ip)
    base = reconcile_feeds(exch_feed, intl_feed, TOL)
    fromfile = reconcile_files(ep, ip, TOL, fmt="jsonl", n_buckets=8)
    assert _summarize(fromfile) == _summarize(base)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
