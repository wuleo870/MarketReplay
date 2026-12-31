"""Deterministic, synthetic inputs shared by benchmark passes."""

from itertools import islice
from random import Random
from typing import NamedTuple

from .order_book import OrderBook, Side

WORKLOADS = ("post8", "post256", "fifo", "sweep", "mixed")


class Event(NamedTuple):
    kind: str
    order_id: int
    side: Side | None
    price: int | None
    quantity: int | None


def dispatch(book: OrderBook, event: Event):
    kind, order_id, side, price, quantity = event
    if kind == "limit":
        return book.add_limit_order(order_id, side, price, quantity)
    if kind == "market":
        return book.add_market_order(order_id, side, quantity)
    if kind == "modify":
        return book.modify_order(order_id, price=price, quantity=quantity)
    if kind == "cancel":
        return book.cancel_order(order_id)
    raise ValueError(f"Unknown event kind {kind!r}")


def _posting(levels, rng):
    # Populate every price before timing. The two cases have the same
    # number of live orders, with different numbers of occupied prices.
    for i in range(512):
        side = "buy" if i % 2 == 0 else "sell"
        offset = 1 + (i // 2) % levels
        price = 10000 - offset if side == "buy" else 10000 + offset
        yield Event("limit", i + 1, side, price, 1)
    order_id = 513
    while True:
        side = rng.choice(("buy", "sell"))
        offset = 1 + rng.randrange(256) % levels
        price = 10000 - offset if side == "buy" else 10000 + offset
        yield Event("limit", order_id, side, price, rng.randint(1, 100))
        order_id += 1


def _cycles(name, rng):
    first = 1
    while True:
        side = rng.choice(("buy", "sell"))
        other = "sell" if side == "buy" else "buy"
        step = 1 if side == "buy" else -1
        price = rng.randint(9900, 10100)
        sizes = [rng.randint(2, 100) for _ in range(4)]

        if name in ("fifo", "sweep"):
            # Same fill count, quantity and maker order. Only the prices differ.
            for i, size in enumerate(sizes):
                offset = 0 if name == "fifo" else i * step
                yield Event("limit", first + i, side, price - offset, size)
            yield Event("market", first + 4, other, None, sum(sizes))
            first += 5
            continue

        # Partial fill, size increase, reprice, cancellation, crossing limit,
        # then a market order that clears the remaining two makers.
        a, b, c, d = sizes
        far = price + 4 * step
        yield Event("limit", first, side, price, a)
        yield Event("limit", first + 1, side, price, b)
        yield Event("limit", first + 2, other, far, c)
        yield Event("market", first + 3, other, None, a // 2)
        yield Event("modify", first, None, price, a)
        yield Event("modify", first + 1, None, price + step, b)
        yield Event("cancel", first + 1, None, None, None)
        yield Event("limit", first + 4, side, far, c)
        yield Event("limit", first + 5, side, price, d)
        yield Event("market", first + 6, other, None, a + d)
        first += 7


def make_workload(name: str, size: int, seed: int) -> tuple[list[Event], list[Event]]:
    """Return the untimed setup and exactly size measured messages."""
    if name not in WORKLOADS or type(size) is not int or size <= 0:
        raise ValueError("Expected a known workload and a positive event count")
    rng = Random(seed)
    if name in ("post8", "post256"):
        stream = _posting(8 if name == "post8" else 256, rng)
        setup = list(islice(stream, 512))
    else:
        stream = _cycles(name, rng)
        setup = []
    return setup, list(islice(stream, size))
