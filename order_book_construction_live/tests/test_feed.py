"""Tests for the snapshot + incremental sequencing layer (task 9)."""

import pytest

from order_book import BID, ASK
from feed import FeedHandler


def add_msg(seq, oid, side, price, qty):
    return {"seq": seq, "type": "ADD", "order_id": oid,
            "side": side, "price": price, "qty": qty}


@pytest.fixture
def fh() -> FeedHandler:
    return FeedHandler()


def test_task9_snapshot_loads_book(fh):
    fh.on_snapshot(10, [
        {"order_id": "o1", "side": BID, "price": 100, "qty": 5},
        {"order_id": "o2", "side": ASK, "price": 101, "qty": 7},
    ])
    assert fh.book.best_bid() == 100
    assert fh.book.best_ask() == 101
    assert fh.last_seq == 10


def test_task9_in_order_incrementals_apply(fh):
    fh.on_snapshot(10, [])
    fh.on_incremental(add_msg(11, "o1", BID, 100, 5))
    fh.on_incremental(add_msg(12, "o2", BID, 101, 5))
    assert fh.book.best_bid() == 101
    assert fh.last_seq == 12


def test_task9_duplicate_is_dropped(fh):
    fh.on_snapshot(10, [])
    fh.on_incremental(add_msg(11, "o1", BID, 100, 5))
    fh.on_incremental(add_msg(11, "o1", BID, 100, 5))  # dup seq -> dropped
    assert fh.book.volume_at_price(BID, 100) == 5
    assert fh.last_seq == 11


def test_task9_gap_triggers_recovery_then_snapshot_heals(fh):
    fh.on_snapshot(10, [])
    fh.on_incremental(add_msg(11, "o1", BID, 100, 5))
    fh.on_incremental(add_msg(14, "o4", BID, 104, 5))  # gap (missed 12,13)
    assert fh.in_recovery is True
    # fresh snapshot as of 13 heals the gap; buffered seq 14 then replays
    fh.on_snapshot(13, [{"order_id": "o1", "side": BID, "price": 100, "qty": 5}])
    assert fh.in_recovery is False
    assert fh.last_seq == 14
    assert fh.book.best_bid() == 104
