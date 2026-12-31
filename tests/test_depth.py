import pytest

from marketreplay.order_book import OrderBook


def test_spread_needs_both_sides_and_tracks_best_prices():
    book = OrderBook()
    assert book.spread is None
    assert book.depth("sell") == []
    book.add_limit_order(1, "sell", 104, 4)
    assert book.spread is None
    book.add_limit_order(2, "buy", 99, 3)
    assert book.spread == 5
    book.add_limit_order(3, "sell", 100, 2)
    assert book.spread == 1
    book.add_market_order(4, "buy", 2)
    assert book.spread == 5
    book.cancel_order(1)
    assert book.spread is None


def test_depth_aggregates_sorts_and_returns_independent_snapshots():
    book = OrderBook()
    book.add_limit_order(1, "buy", 98, 1)
    book.add_limit_order(2, "buy", 99, 7)
    book.add_limit_order(3, "buy", 99, 2)
    book.add_limit_order(4, "sell", 102, 3)
    book.add_limit_order(5, "sell", 101, 4)
    assert book.depth("sell", levels=10) == [(101, 4), (102, 3)]
    assert book.depth("buy", levels=1) == [(99, 9)]
    before = book.depth("buy")
    book.add_market_order(6, "sell", 5)
    assert before == [(99, 9), (98, 1)]
    assert book.depth("buy") == [(99, 4), (98, 1)]
    book.modify_order(3, price=98, quantity=1)
    assert book.depth("buy") == [(99, 2), (98, 2)]
    book.cancel_order(2)
    assert book.depth("buy") == [(98, 2)]


@pytest.mark.parametrize(
    "side,levels", [("hold", 1), ("sell", 0), ("buy", -1), ("buy", 1.0), ("buy", True)]
)
def test_depth_validates_arguments_even_for_an_empty_book(side, levels):
    with pytest.raises(ValueError):
        OrderBook().depth(side, levels)
