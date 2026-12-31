import pytest

from marketreplay.order_book import OrderBook, Trade


def test_cancel_from_middle_preserves_fifo_and_retires_id():
    book = OrderBook()
    for order_id in (3, 2, 1):
        book.add_limit_order(order_id, "buy", 100, 2)
    assert book.cancel_order(2) == 2
    with pytest.raises(KeyError):
        book.cancel_order(2)
    with pytest.raises(ValueError, match="duplicate"):
        book.add_limit_order(2, "sell", 99, 1)
    assert book.add_market_order(4, "sell", 6) == [
        Trade(3, 4, 100, 2),
        Trade(1, 4, 100, 2),
    ]


def test_cancel_partial_order_exposes_next_best_price():
    book = OrderBook()
    book.add_limit_order(1, "sell", 100, 5)
    book.add_limit_order(2, "sell", 101, 4)
    book.add_market_order(3, "buy", 2)
    assert book.cancel_order(1) == 3
    assert book.best_ask == 101
    assert book.cancel_order(2) == 4
    assert book.best_ask is None


@pytest.mark.parametrize("order_id", ["maker", "taker", "expired", "unknown"])
def test_inactive_orders_cannot_be_cancelled(order_id):
    book = OrderBook()
    book.add_limit_order("maker", "buy", 100, 1)
    book.add_limit_order("taker", "sell", 100, 1)
    book.add_market_order("expired", "buy", 2)
    with pytest.raises(KeyError):
        book.cancel_order(order_id)


@pytest.mark.parametrize("bad_id", [True, 1.0, [], ""])
def test_invalid_id_cannot_cancel_order_one(bad_id):
    book = OrderBook()
    book.add_limit_order(1, "buy", 99, 3)
    with pytest.raises(ValueError):
        book.cancel_order(bad_id)
    assert book.cancel_order(1) == 3


@pytest.mark.parametrize("size", [1, 3])
def test_reduction_or_no_change_keeps_time_priority(size):
    book = OrderBook()
    book.add_limit_order("a", "sell", 100, 3)
    book.add_limit_order("b", "sell", 100, 3)
    assert book.modify_order("a", price=100, quantity=size) == []
    assert book.add_market_order("c", "buy", size) == [Trade("a", "c", 100, size)]


def test_increase_is_relative_to_remaining_size_after_a_fill():
    book = OrderBook()
    book.add_limit_order(1, "buy", 99, 10)
    book.add_limit_order(2, "buy", 99, 3)
    book.add_market_order(3, "sell", 8)
    # Four is less than the original ten, but more than the two left.
    assert book.modify_order(1, quantity=4) == []
    assert book.add_market_order(4, "sell", 7) == [
        Trade(2, 4, 99, 3),
        Trade(1, 4, 99, 4),
    ]


def test_move_behind_an_existing_order_at_the_new_price():
    book = OrderBook()
    book.add_limit_order(1, "sell", 102, 2)
    book.add_limit_order(2, "sell", 101, 3)
    book.modify_order(1, price=101)
    assert book.add_market_order(3, "buy", 5) == [
        Trade(2, 3, 101, 3),
        Trade(1, 3, 101, 2),
    ]
    assert book.best_ask is None


def test_reprice_can_cross_and_leave_cancellable_remainder():
    book = OrderBook()
    book.add_limit_order(1, "buy", 97, 10)
    book.add_limit_order(2, "sell", 98, 1)
    book.add_limit_order(3, "sell", 99, 2)
    assert book.modify_order(1, price=100, quantity=5) == [
        Trade(2, 1, 98, 1),
        Trade(3, 1, 99, 2),
    ]
    assert (book.best_bid, book.best_ask) == (100, None)
    assert book.cancel_order(1) == 2
    assert book.best_bid is None


def test_reprice_uses_only_remaining_quantity_and_can_fully_execute():
    book = OrderBook()
    book.add_limit_order(1, "sell", 100, 8)
    book.add_market_order(2, "buy", 5)
    book.add_limit_order(3, "buy", 99, 4)
    assert book.modify_order(1, price=98) == [Trade(3, 1, 99, 3)]
    with pytest.raises(KeyError):
        book.modify_order(1, price=100)
    with pytest.raises(ValueError, match="duplicate"):
        book.add_market_order(1, "sell", 1)
    assert book.cancel_order(3) == 1


@pytest.mark.parametrize(
    "change",
    [{}, {"price": -1}, {"quantity": 0}, {"quantity": True}, {"price": 99.5},
     {"price": 110, "quantity": -1}],
)
def test_invalid_change_preserves_size_and_queue_position(change):
    book = OrderBook()
    book.add_limit_order(1, "buy", 100, 2)
    book.add_limit_order(2, "buy", 100, 1)
    book.add_limit_order(3, "sell", 105, 1)
    with pytest.raises(ValueError):
        book.modify_order(1, **change)
    assert book.add_market_order(4, "sell", 2) == [Trade(1, 4, 100, 2)]
    assert book.best_ask == 105
