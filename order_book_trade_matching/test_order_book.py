from order_book import OrderBook, Side, OrderType


def show(title, book):
    print(f"\n== {title} ==")
    print("depth:", book.depth())


def test_basic_match():
    b = OrderBook("TEST")
    # rest two asks
    assert b.submit(1, Side.SELL, 101, 10) == []
    assert b.submit(2, Side.SELL, 102, 5) == []
    assert b.best_ask() == 101
    # incoming buy crosses both partially
    trades = b.submit(3, Side.BUY, 102, 12)
    assert len(trades) == 2, trades
    assert trades[0].price == 101 and trades[0].quantity == 10
    assert trades[1].price == 102 and trades[1].quantity == 2
    # remaining 3 of order 2 rests on ask
    assert b.best_ask() == 102
    assert b.asks[102].total_qty == 3
    assert b.best_bid() is None  # buy fully filled
    print("test_basic_match OK")


def test_price_time_priority():
    b = OrderBook("TEST")
    b.submit(1, Side.BUY, 100, 5)   # earlier
    b.submit(2, Side.BUY, 100, 5)   # later, same price
    # sell 6 -> should hit order 1 fully (5) then order 2 (1)
    trades = b.submit(3, Side.SELL, 100, 6)
    assert trades[0].maker_id == 1 and trades[0].quantity == 5
    assert trades[1].maker_id == 2 and trades[1].quantity == 1
    assert b.bids[100].total_qty == 4  # order 2 has 4 left
    print("test_price_time_priority OK")


def test_cancel_o1():
    b = OrderBook("TEST")
    b.submit(1, Side.BUY, 100, 5)
    b.submit(2, Side.BUY, 100, 5)
    assert b.cancel(1) is True
    assert b.cancel(999) is False
    # order 2 should now be first
    trades = b.submit(3, Side.SELL, 100, 3)
    assert trades[0].maker_id == 2
    print("test_cancel_o1 OK")


def test_modify_keeps_priority_on_decrease():
    b = OrderBook("TEST")
    b.submit(1, Side.BUY, 100, 10)
    b.submit(2, Side.BUY, 100, 10)
    # decrease order 1 qty, same price -> keeps front of queue
    b.modify(1, 100, 4)
    trades = b.submit(3, Side.SELL, 100, 5)
    assert trades[0].maker_id == 1 and trades[0].quantity == 4
    assert trades[1].maker_id == 2 and trades[1].quantity == 1
    print("test_modify_keeps_priority_on_decrease OK")


def test_modify_price_loses_priority():
    b = OrderBook("TEST")
    b.submit(1, Side.BUY, 100, 10)   # earlier
    b.submit(2, Side.BUY, 100, 10)   # later
    # move order 1 to 101 then back to 100 -> loses priority (goes behind 2)
    # same price same qty -> still cancel+add (loses priority)
    b.modify(1, 100, 10)
    trades = b.submit(3, Side.SELL, 100, 11)
    # order 2 is now first
    assert trades[0].maker_id == 2
    assert trades[1].maker_id == 1
    print("test_modify_price_loses_priority OK")


def test_market_order():
    b = OrderBook("TEST")
    b.submit(1, Side.SELL, 101, 3)
    b.submit(2, Side.SELL, 103, 3)
    trades = b.submit(3, Side.BUY, 0, 4, OrderType.MARKET)  # price ignored
    assert trades[0].price == 101 and trades[0].quantity == 3
    assert trades[1].price == 103 and trades[1].quantity == 1
    # leftover does not rest
    assert b.best_bid() is None
    print("test_market_order OK")


def test_ioc():
    b = OrderBook("TEST")
    b.submit(1, Side.SELL, 101, 3)
    trades = b.submit(2, Side.BUY, 101, 10, OrderType.IOC)
    assert trades[0].quantity == 3
    assert b.best_bid() is None  # remainder cancelled, never rests
    print("test_ioc OK")


def test_fok_kills():
    b = OrderBook("TEST")
    b.submit(1, Side.SELL, 101, 3)
    # need 10 but only 3 available -> killed, no trades, book unchanged
    trades = b.submit(2, Side.BUY, 101, 10, OrderType.FOK)
    assert trades == []
    assert b.best_ask() == 101 and b.asks[101].total_qty == 3
    print("test_fok_kills OK")


def test_fok_fills():
    b = OrderBook("TEST")
    b.submit(1, Side.SELL, 101, 3)
    b.submit(2, Side.SELL, 102, 8)
    # 11 available >= 10
    trades = b.submit(3, Side.BUY, 102, 10, OrderType.FOK)
    assert sum(t.quantity for t in trades) == 10
    print("test_fok_fills OK")


def test_determinism_replay():
    events = [
        (1, Side.BUY, 100, 5, OrderType.LIMIT),
        (2, Side.SELL, 101, 5, OrderType.LIMIT),
        (3, Side.BUY, 101, 3, OrderType.LIMIT),
        (4, Side.SELL, 100, 2, OrderType.LIMIT),
    ]

    def run():
        bk = OrderBook("TEST")
        out = []
        for oid, side, px, qty, ot in events:
            out.extend(bk.submit(oid, side, px, qty, ot))
        return [(t.seq, t.price, t.quantity, t.taker_id, t.maker_id) for t in out]

    assert run() == run(), "non-deterministic!"
    print("test_determinism_replay OK")


if __name__ == "__main__":
    test_basic_match()
    test_price_time_priority()
    test_cancel_o1()
    test_modify_keeps_priority_on_decrease()
    test_modify_price_loses_priority()
    test_market_order()
    test_ioc()
    test_fok_kills()
    test_fok_fills()
    test_determinism_replay()
    print("\nALL TESTS PASSED")
