import pytest

from marketreplay.order_book import OrderBook, Trade


@pytest.mark.parametrize(
    "maker,taker,better,worse",
    [("buy", "sell", 102, 100), ("sell", "buy", 98, 100)],
)
def test_market_sweeps_in_price_time_order(maker, taker, better, worse):
    book = OrderBook()
    book.add_limit_order(1, maker, worse, 4)
    book.add_limit_order(2, maker, better, 3)
    book.add_limit_order(3, maker, better, 2)
    assert book.add_market_order(4, taker, 6) == [
        Trade(2, 4, better, 3),
        Trade(3, 4, better, 2),
        Trade(1, 4, worse, 1),
    ]
    assert book.add_market_order(5, taker, 10) == [Trade(1, 5, worse, 3)]
    assert (book.best_bid, book.best_ask) == (None, None)
    assert book.add_limit_order(6, maker, worse, 10) == []


def test_market_without_liquidity_expires_and_consumes_id():
    book = OrderBook()
    book.add_limit_order("A", "buy", 100, 3)
    assert book.add_market_order("B", "buy", 5) == []
    with pytest.raises(ValueError, match="duplicate"):
        book.add_limit_order("B", "sell", 100, 5)
    with pytest.raises(ValueError, match="duplicate"):
        book.add_market_order("A", "sell", 3)
    assert book.add_market_order("C", "sell", 5) == [Trade("A", "C", 100, 3)]


@pytest.mark.parametrize("side,size", [("hold", 1), ("buy", 0), ("buy", True)])
def test_rejected_market_preserves_id_and_book(side, size):
    book = OrderBook()
    book.add_limit_order(1, "sell", 100, 1)
    with pytest.raises(ValueError):
        book.add_market_order(2, side, size)
    assert book.add_market_order(2, "buy", 1) == [Trade(1, 2, 100, 1)]


def test_none_limit_cannot_accidentally_trigger_a_market_order():
    book = OrderBook()
    book.add_limit_order(1, "sell", 1, 1)
    with pytest.raises(ValueError, match="price"):
        book.add_limit_order(2, "buy", None, 1)
    assert book.add_limit_order(2, "buy", 1, 1) == [Trade(1, 2, 1, 1)]
