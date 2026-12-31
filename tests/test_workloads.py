"""Check the controls and matching semantics before timing synthetic events."""

from collections import Counter

import pytest

from marketreplay.order_book import OrderBook, Trade
from marketreplay.workloads import dispatch, make_workload


@pytest.mark.parametrize("name", ["post8", "post256", "fifo", "sweep", "mixed"])
def test_reproducible_streams_can_stop_mid_cycle(name):
    full_setup, full_stream = make_workload(name, 53, seed=17)
    for size in (1, 4, 5, 7, 53):
        setup, events = make_workload(name, size, seed=17)
        assert len(events) == size
        assert (setup, events) == (full_setup, full_stream[:size])
        book = OrderBook()
        for event in setup + events:
            dispatch(book, event)
    assert full_stream != make_workload(name, 53, seed=18)[1]


def without_prices(events):
    return [(kind, oid, side, size) for kind, oid, side, _, size in events]


def test_posting_changes_price_count_but_keeps_order_flow():
    narrow = make_workload("post8", 73, seed=3)
    wide = make_workload("post256", 73, seed=3)
    for left, right in zip(narrow, wide, strict=True):
        assert without_prices(left) == without_prices(right)

    for (setup, events), count in [(narrow, 8), (wide, 256)]:
        book = OrderBook()
        assert Counter(e.side for e in setup) == {"buy": 256, "sell": 256}
        totals = {"buy": Counter(), "sell": Counter()}
        for event in setup + events:
            kind, _, side, price, size = event
            assert kind == "limit"
            assert dispatch(book, event) == []
            totals[side][price] += size
        for side, expected in totals.items():
            prices = {e.price for e in setup if e.side == side}
            assert len(prices) == count
            assert set(expected) == prices
            assert dict(book.depth(side)) == expected


def test_crossing_changes_levels_consumed_but_keeps_order_flow():
    setups, streams = zip(*(make_workload(name, 30, 42) for name in ("fifo", "sweep")))
    assert not any(setups)
    assert without_prices(streams[0]) == without_prices(streams[1])
    for events, count in zip(streams, (1, 4), strict=True):
        book = OrderBook()
        for start in range(0, len(events), 5):
            makers = events[start : start + 4]
            market = events[start + 4]
            kind, taker, side, _, size = market
            assert kind == "market"
            assert size == sum(e.quantity for e in makers)
            assert len({e.price for e in makers}) == count
            for event in makers:
                assert event.kind == "limit" and event.side != side
                assert dispatch(book, event) == []
            assert makers == sorted(
                makers, key=lambda e: e.price, reverse=side == "sell"
            )
            expected = [Trade(oid, taker, p, q) for _, oid, _, p, q in makers]
            assert dispatch(book, market) == expected
            assert book.best_bid is book.best_ask is None


def test_mixed_cycles_restore_size_and_clear_the_book():
    setup, events = make_workload("mixed", 50, seed=42)
    assert not setup
    book = OrderBook()
    for start in range(0, len(events), 10):
        cycle = events[start : start + 10]
        assert Counter(e.kind for e in cycle) == {
            "limit": 5,
            "market": 2,
            "modify": 2,
            "cancel": 1,
        }
        a, b, c, partial, _, reprice, _, cross, d, sweep = cycle
        result = [dispatch(book, event) for event in cycle[:6]]
        assert reprice.price != b.price
        assert book.depth(b.side) == [
            (reprice.price, b.quantity),
            (a.price, a.quantity),
        ]
        result.extend(dispatch(book, event) for event in cycle[6:])
        assert result[:3] == [[], [], []]
        assert result[3] == [
            Trade(a.order_id, partial.order_id, a.price, a.quantity // 2)
        ]
        assert result[4:7] == [[], [], b.quantity]
        assert result[7] == [Trade(c.order_id, cross.order_id, c.price, c.quantity)]
        assert result[8] == []
        assert result[9] == [
            Trade(a.order_id, sweep.order_id, a.price, a.quantity),
            Trade(d.order_id, sweep.order_id, d.price, d.quantity),
        ]
        assert book.best_bid is book.best_ask is None
