"""Cross-check mixed event streams against a flat, arrival-ordered dictionary."""

from collections import Counter
from random import Random

import pytest

from marketreplay.order_book import OrderBook, Trade


def match(live, order_id, side, limit, quantity):
    # Python's stable sort keeps insertion order when prices tie.
    makers = [i for i in live if live[i][0] != side]
    makers.sort(key=lambda i: live[i][1], reverse=side == "sell")
    trades = []
    for maker in makers:
        other, price, size = live[maker]
        if limit is not None:
            if side == "buy" and price > limit:
                break
            if side == "sell" and price < limit:
                break
        fill = min(size, quantity)
        trades.append(Trade(maker, order_id, price, fill))
        if fill == size:
            del live[maker]
        else:
            live[maker] = other, price, size - fill
        quantity -= fill
        if not quantity:
            break
    if quantity and limit is not None:
        live[order_id] = side, limit, quantity
    return trades


def check_quotes(book, live, step):
    totals = {"buy": Counter(), "sell": Counter()}
    for side, price, size in live.values():
        totals[side][price] += size
    for side, prices in totals.items():
        depth = sorted(prices.items(), reverse=side == "buy")
        assert book.depth(side) == depth, step
        assert book.depth(side, levels=2) == depth[:2], step
    bid = max(totals["buy"], default=None)
    ask = min(totals["sell"], default=None)
    assert (book.best_bid, book.best_ask) == (bid, ask), step
    if bid is None or ask is None:
        assert book.spread is None, step
    else:
        assert bid < ask, step
        assert book.spread == ask - bid, step


def check_queues(book, live, accepted, step):
    # A depth snapshot can hide a stale order ID or a swap in FIFO priority.
    assert book._seen_ids == accepted, step
    assert book._active == {i: (s, p) for i, (s, p, _) in live.items()}, step
    for side, levels in (("buy", book._bids), ("sell", book._asks)):
        for price, queue in levels.items():
            assert queue and all(size > 0 for size in queue.values()), step
            expected = [
                (order_id, size)
                for order_id, (s, p, size) in live.items()
                if (s, p) == (side, price)
            ]
            assert list(queue.items()) == expected, step


@pytest.mark.parametrize("seed", [7, 121, 401])
def test_mixed_events(seed):
    rng = Random(seed)
    live = {}
    accepted = set()
    book = OrderBook()
    actions = ["limit"] * 6 + ["market", "cancel", "resize", "replace"]
    for step in range(1, 501):
        action = rng.choice(actions) if live else "limit"
        side = rng.choice(("buy", "sell"))
        price = rng.randint(98, 102)
        size = rng.randint(1, 8)
        if action == "limit":
            accepted.add(step)
            actual = book.add_limit_order(step, side, price, size)
            expected = match(live, step, side, price, size)
        elif action == "market":
            accepted.add(step)
            actual = book.add_market_order(step, side, size)
            expected = match(live, step, side, None, size)
        elif action == "cancel":
            target = rng.choice(list(live))
            actual = book.cancel_order(target)
            expected = live.pop(target)[2]
        else:
            target = rng.choice(list(live))
            side, old_price, remaining = live[target]
            if action == "resize":
                price = old_price
                actual = book.modify_order(target, quantity=size)
            else:
                actual = book.modify_order(target, price=price, quantity=size)
            if price == old_price and size <= remaining:
                live[target] = side, price, size  # update in place keeps priority
                expected = []
            else:
                del live[target]
                expected = match(live, target, side, price, size)
        assert actual == expected, (step, action)
        check_quotes(book, live, step)
        check_queues(book, live, accepted, step)
