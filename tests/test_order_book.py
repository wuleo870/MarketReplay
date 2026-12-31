import pytest

from marketreplay.order_book import OrderBook, Trade


def test_non_crossing_orders_update_only_the_best_quotes():
    book = OrderBook()
    assert (book.best_bid, book.best_ask) == (None, None)

    assert book.add_limit_order(1, "buy", 99, 5) == []
    assert (book.best_bid, book.best_ask) == (99, None)
    assert book.add_limit_order(2, "sell", 104, 3) == []
    assert book.add_limit_order(3, "buy", 101, 2) == []
    assert book.add_limit_order(4, "sell", 102, 2) == []
    assert book.add_limit_order(5, "buy", 98, 1) == []
    assert (book.best_bid, book.best_ask) == (101, 102)


@pytest.mark.parametrize("maker,taker", [("buy", "sell"), ("sell", "buy")])
def test_equal_prices_match_and_remove_empty_levels(maker, taker):
    book = OrderBook()
    book.add_limit_order(1, maker, 100, 4)
    assert book.add_limit_order(2, taker, 100, 4) == [Trade(1, 2, 100, 4)]
    assert (book.best_bid, book.best_ask) == (None, None)


@pytest.mark.parametrize(
    "maker,taker,better,worse,limit",
    [("sell", "buy", 99, 100, 101), ("buy", "sell", 101, 100, 99)],
)
def test_price_beats_arrival_time_and_each_trade_uses_the_resting_price(
    maker, taker, better, worse, limit
):
    book = OrderBook()
    book.add_limit_order(1, maker, worse, 3)
    book.add_limit_order(2, maker, better, 2)
    assert book.add_limit_order(3, taker, limit, 5) == [
        Trade(2, 3, better, 2),
        Trade(1, 3, worse, 3),
    ]
    assert (book.best_bid, book.best_ask) == (None, None)


@pytest.mark.parametrize("maker,taker", [("buy", "sell"), ("sell", "buy")])
def test_partial_fill_keeps_its_place_in_the_queue(maker, taker):
    book = OrderBook()
    # IDs deliberately arrive out of numerical order.
    book.add_limit_order(30, maker, 100, 5)
    book.add_limit_order(10, maker, 100, 3)
    assert book.add_limit_order(40, taker, 100, 2) == [Trade(30, 40, 100, 2)]
    assert book.add_limit_order(50, taker, 100, 4) == [
        Trade(30, 50, 100, 3),
        Trade(10, 50, 100, 1),
    ]
    assert book.add_limit_order(60, taker, 100, 2) == [Trade(10, 60, 100, 2)]
    assert (book.best_bid, book.best_ask) == (None, None)


def test_buy_stops_at_its_limit_and_remainder_rests_at_that_limit():
    book = OrderBook()
    book.add_limit_order(1, "sell", 99, 2)
    book.add_limit_order(2, "sell", 101, 3)
    assert book.add_limit_order(3, "buy", 100, 5) == [Trade(1, 3, 99, 2)]
    assert (book.best_bid, book.best_ask) == (100, 101)
    assert book.add_limit_order(4, "sell", 100, 3) == [Trade(3, 4, 100, 3)]
    assert (book.best_bid, book.best_ask) == (None, 101)


def test_sell_stops_at_its_limit_and_remainder_rests_at_that_limit():
    book = OrderBook()
    book.add_limit_order(1, "buy", 101, 2)
    book.add_limit_order(2, "buy", 99, 3)
    assert book.add_limit_order(3, "sell", 100, 5) == [Trade(1, 3, 101, 2)]
    assert (book.best_bid, book.best_ask) == (99, 100)
    assert book.add_limit_order(4, "buy", 100, 3) == [Trade(3, 4, 100, 3)]
    assert (book.best_bid, book.best_ask) == (99, None)


def test_duplicate_cannot_trade_or_change_a_resting_order():
    book = OrderBook()
    book.add_limit_order("first", "sell", 100, 5)
    with pytest.raises(ValueError, match="duplicate"):
        book.add_limit_order("first", "buy", 101, 3)
    assert book.add_limit_order("second", "buy", 100, 5) == [
        Trade("first", "second", 100, 5)
    ]


@pytest.mark.parametrize("used_id", [1, 2])
def test_id_stays_used_after_a_complete_fill(used_id):
    book = OrderBook()
    book.add_limit_order(1, "buy", 100, 1)
    book.add_limit_order(2, "sell", 100, 1)
    with pytest.raises(ValueError, match="duplicate"):
        book.add_limit_order(used_id, "buy", 100, 2)
    assert (book.best_bid, book.best_ask) == (None, None)


@pytest.mark.parametrize(
    "side,price,quantity",
    [
        ("hold", 100, 1),
        ("buy", 0, 1),
        ("buy", -1, 1),
        ("buy", 100.0, 1),
        ("buy", True, 1),
        ("buy", 100, 0),
        ("buy", 100, -1),
        ("buy", 100, 1.5),
        ("buy", 100, True),
    ],
)
def test_invalid_input_preserves_liquidity_and_does_not_consume_id(
    side, price, quantity
):
    book = OrderBook()
    book.add_limit_order(1, "sell", 100, 2)
    with pytest.raises(ValueError):
        book.add_limit_order(2, side, price, quantity)
    assert (book.best_bid, book.best_ask) == (None, 100)
    assert book.add_limit_order(2, "buy", 100, 2) == [Trade(1, 2, 100, 2)]


@pytest.mark.parametrize("order_id", [None, "", "  ", True, 1.0])
def test_invalid_id_is_rejected(order_id):
    book = OrderBook()
    with pytest.raises(ValueError, match="order_id"):
        book.add_limit_order(order_id, "buy", 100, 5)
    assert (book.best_bid, book.best_ask) == (None, None)


def test_ids_and_resting_orders_are_local_to_one_book():
    first, second = OrderBook(), OrderBook()
    first.add_limit_order(1, "sell", 100, 1)
    assert second.add_limit_order(1, "buy", 100, 1) == []
    assert (first.best_bid, first.best_ask) == (None, 100)
    assert (second.best_bid, second.best_ask) == (100, None)
