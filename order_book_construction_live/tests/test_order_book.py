"""
Test harness for the live practice. Tests are grouped by task via keywords so
you can run them one stage at a time:

    pytest tests/ -k task0
    pytest tests/ -k task1
    pytest tests/                 # full suite

Every test below should pass once the corresponding TODO in order_book.py is
done. Don't edit the tests to make them pass -- that's cheating yourself out of
the practice. (If you genuinely disagree with an expected value, that's a great
thing to argue with your "interviewer".)
"""

import pytest

from order_book import BID, ASK, OrderBook, OrderBookError


@pytest.fixture
def book() -> OrderBook:
    return OrderBook()


# --------------------------------------------------------------------------- #
# task0 -- lazy-deletion bug fix in best_bid / best_ask
# --------------------------------------------------------------------------- #
def test_task0_best_of_empty_book(book):
    assert book.best_bid() is None
    assert book.best_ask() is None


def test_task0_best_bid_ask_basic(book):
    book.add("o1", BID, 100, 10)
    book.add("o2", ASK, 101, 5)
    assert book.best_bid() == 100
    assert book.best_ask() == 101


def test_task0_best_bid_not_stale_after_cancel(book):
    # The whole point: cancelling the best level must not leave a stale top.
    book.add("o1", BID, 100, 10)
    book.add("o2", BID, 99, 10)
    book.cancel("o1")                 # depends on task1, but task0 is what reads
    assert book.best_bid() == 99


def test_task0_multiple_orders_same_price(book):
    book.add("o1", BID, 100, 10)
    book.add("o2", BID, 100, 5)       # pushes a duplicate price onto the heap
    assert book.best_bid() == 100
    book.cancel("o1")
    assert book.best_bid() == 100     # level still alive via o2


# --------------------------------------------------------------------------- #
# task1 -- cancel (partial + full)
# --------------------------------------------------------------------------- #
def test_task1_full_cancel_removes_order(book):
    book.add("o1", BID, 100, 10)
    book.cancel("o1")
    assert book.best_bid() is None
    assert "o1" not in book.orders


def test_task1_partial_cancel_shrinks_level(book):
    book.add("o1", BID, 100, 10)
    book.cancel("o1", 3)
    assert book.volume_at_price(BID, 100) == 7
    assert book.orders["o1"].qty == 7


def test_task1_partial_then_full(book):
    book.add("o1", BID, 100, 10)
    book.cancel("o1", 4)
    book.cancel("o1", 6)              # remaining qty -> full cancel
    assert book.best_bid() is None


def test_task1_cancel_qty_at_or_above_resting_is_full(book):
    book.add("o1", BID, 100, 10)
    book.cancel("o1", 100)
    assert book.best_bid() is None


def test_task1_cancel_nonpositive_qty_raises(book):
    book.add("o1", BID, 100, 10)
    with pytest.raises(OrderBookError):
        book.cancel("o1", 0)


# --------------------------------------------------------------------------- #
# task2 -- modify
# --------------------------------------------------------------------------- #
def test_task2_modify_qty_same_price(book):
    book.add("o1", BID, 100, 10)
    book.modify("o1", 100, 4)
    assert book.volume_at_price(BID, 100) == 4
    assert book.best_bid() == 100


def test_task2_modify_price_requeues(book):
    book.add("o1", BID, 100, 10)
    book.modify("o1", 102, 10)
    assert book.best_bid() == 102
    assert book.volume_at_price(BID, 100) == 0


def test_task2_modify_to_zero_qty_cancels(book):
    book.add("o1", BID, 100, 10)
    book.modify("o1", 100, 0)
    assert book.best_bid() is None


# --------------------------------------------------------------------------- #
# task3 -- mid / spread / volume_at_price
# --------------------------------------------------------------------------- #
def test_task3_spread_and_mid(book):
    book.add("o1", BID, 100, 10)
    book.add("o2", ASK, 104, 5)
    assert book.spread() == 4
    assert book.mid() == 102.0


def test_task3_mid_none_when_one_side_empty(book):
    book.add("o1", BID, 100, 10)
    assert book.mid() is None
    assert book.spread() is None


def test_task3_volume_at_price(book):
    book.add("o1", BID, 100, 10)
    book.add("o2", BID, 100, 5)
    assert book.volume_at_price(BID, 100) == 15
    assert book.volume_at_price(BID, 99) == 0


# --------------------------------------------------------------------------- #
# task4 -- top_k depth
# --------------------------------------------------------------------------- #
def test_task4_top_k_bids_descending(book):
    book.add("o1", BID, 100, 10)
    book.add("o2", BID, 102, 5)
    book.add("o3", BID, 101, 7)
    assert book.top_k(BID, 2) == [(102, 5), (101, 7)]


def test_task4_top_k_asks_ascending(book):
    book.add("o1", ASK, 105, 4)
    book.add("o2", ASK, 103, 6)
    book.add("o3", ASK, 104, 2)
    assert book.top_k(ASK, 2) == [(103, 6), (104, 2)]


def test_task4_top_k_more_than_available(book):
    book.add("o1", BID, 100, 10)
    assert book.top_k(BID, 5) == [(100, 10)]


# --------------------------------------------------------------------------- #
# task6 -- get_vwap (quote, no mutation)
# --------------------------------------------------------------------------- #
def test_task6_vwap_single_level(book):
    book.add("o1", ASK, 100, 10)
    assert book.get_vwap(ASK, 5) == 100.0


def test_task6_vwap_walks_levels(book):
    book.add("o1", ASK, 100, 10)
    book.add("o2", ASK, 101, 10)
    # fill 15: 10@100 + 5@101 = 1505 / 15
    assert book.get_vwap(ASK, 15) == pytest.approx(1505 / 15)


def test_task6_vwap_insufficient_liquidity(book):
    book.add("o1", ASK, 100, 10)
    assert book.get_vwap(ASK, 50) is None


def test_task6_vwap_does_not_mutate(book):
    book.add("o1", ASK, 100, 10)
    book.get_vwap(ASK, 5)
    assert book.volume_at_price(ASK, 100) == 10


# --------------------------------------------------------------------------- #
# task7 -- execute_market_order (mutates the book)
# --------------------------------------------------------------------------- #
def test_task7_market_buy_consumes_asks(book):
    book.add("o1", ASK, 100, 6)
    book.add("o2", ASK, 101, 6)
    fills = book.execute_market_order(BID, 9)   # buy 9, lifts asks
    assert fills == [(100, 6), (101, 3)]
    assert book.best_ask() == 101
    assert book.volume_at_price(ASK, 101) == 3


def test_task7_market_order_partial_fill(book):
    book.add("o1", ASK, 100, 4)
    fills = book.execute_market_order(BID, 10)
    assert fills == [(100, 4)]
    assert book.best_ask() is None
