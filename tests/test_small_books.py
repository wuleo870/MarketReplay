"""Compare short order streams with a deliberately slow, per-unit model."""

from itertools import product

import pytest

from marketreplay.order_book import OrderBook, Trade


def match_one_unit_at_a_time(units, order_id, side, limit, quantity):
    """Each list entry is one unfilled unit, in original arrival order."""
    fills = []
    for _ in range(quantity):
        if side == "buy":
            eligible = [u for u in units if u[0] == "sell" and u[1] <= limit]
            choose = min
        else:
            eligible = [u for u in units if u[0] == "buy" and u[1] >= limit]
            choose = max

        if not eligible:
            units.append((side, limit, order_id))
            continue

        # min and max take the first item when prices tie.
        unit = choose(eligible, key=lambda u: u[1])
        units.remove(unit)
        _, price, maker_id = unit

        # Combine adjacent units from the same maker into a single trade.
        size = 1
        if fills and fills[-1].maker_id == maker_id:
            size += fills.pop().quantity
        fills.append(Trade(maker_id, order_id, price, size))
    return fills


def quotes(units):
    bids = [price for side, price, _ in units if side == "buy"]
    asks = [price for side, price, _ in units if side == "sell"]
    return max(bids, default=None), min(asks, default=None)


def check_stream(stream):
    book = OrderBook()
    units = []

    def submit(order_id, side, limit, quantity):
        expected = match_one_unit_at_a_time(units, order_id, side, limit, quantity)
        assert book.add_limit_order(order_id, side, limit, quantity) == expected, stream
        assert (book.best_bid, book.best_ask) == quotes(units), stream

    # IDs deliberately differ from arrival order.
    for order_id, event in zip((70, 9, 40, 3), stream, strict=True):
        submit(order_id, *event)
        for side, price in (("buy", 105), ("sell", 95)):
            with pytest.raises(ValueError, match="duplicate"):
                book.add_limit_order(order_id, side, price, 12)
            assert (book.best_bid, book.best_ask) == quotes(units), stream

    # Expose any hidden discrepancy in quantities or queue order by sweeping
    # exactly the expected residual volume on each side.
    for order_id, side, price in ((10, "buy", 105), (11, "sell", 95)):
        size = sum(resting_side != side for resting_side, _, _ in units)
        if size:
            submit(order_id, side, price, size)
    assert (book.best_bid, book.best_ask) == (None, None), stream


def test_all_four_order_streams_on_a_small_grid():
    events = product(("buy", "sell"), (99, 100, 101), (1, 2))
    for stream in product(events, repeat=4):
        check_stream(stream)
