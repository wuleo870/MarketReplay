"""Price-time matching for a single instrument. Prices are integer ticks."""

from collections import OrderedDict
from dataclasses import dataclass
from typing import Literal

OrderId = int | str
Side = Literal["buy", "sell"]
# Price -> FIFO queue of order IDs and their remaining quantities.
_Levels = dict[int, OrderedDict[OrderId, int]]


def _check_id(order_id: OrderId) -> None:
    valid_text_id = isinstance(order_id, str) and bool(order_id.strip())
    if type(order_id) is not int and not valid_text_id:
        raise ValueError("order_id must be an integer or a nonblank string")


def _check_side(side: Side) -> None:
    if side not in ("buy", "sell"):
        raise ValueError("side must be 'buy' or 'sell'")


def _check_positive(name: str, value: int) -> None:
    # bool is a subclass of int, but True is not a valid size or price.
    if type(value) is not int or value <= 0:
        raise ValueError(f"{name} must be a positive integer")


@dataclass(frozen=True)
class Trade:
    """One fill between a resting maker and the incoming taker."""

    maker_id: OrderId
    taker_id: OrderId
    price: int
    quantity: int


class OrderBook:
    """A single book with one first-in, first-out queue per price and side."""

    def __init__(self) -> None:
        self._bids: _Levels = {}
        self._asks: _Levels = {}
        self._active: dict[OrderId, tuple[Side, int]] = {}
        self._seen_ids: set[OrderId] = set()

    def _levels(self, side: Side) -> _Levels:
        return self._bids if side == "buy" else self._asks

    @property
    def best_bid(self) -> int | None:
        return max(self._bids, default=None)

    @property
    def best_ask(self) -> int | None:
        return min(self._asks, default=None)

    @property
    def spread(self) -> int | None:
        """Return the spread in ticks, or None if either side is empty."""
        bid, ask = self.best_bid, self.best_ask
        if bid is None or ask is None:
            return None
        return ask - bid

    def depth(self, side: Side, levels: int | None = None) -> list[tuple[int, int]]:
        """Snapshot (price, total remaining quantity) pairs, best price first."""
        _check_side(side)
        if levels is not None:
            _check_positive("levels", levels)
        queues = self._levels(side)
        prices = sorted(queues, reverse=side == "buy")
        return [(p, sum(queues[p].values())) for p in prices[:levels]]

    def add_limit_order(
        self, order_id: OrderId, side: Side, price: int, quantity: int
    ) -> list[Trade]:
        """Return fills in execution order and queue any unfilled quantity."""
        _check_positive("price", price)
        self._accept(order_id, side, quantity)
        return self._execute(order_id, side, price, quantity)

    def add_market_order(
        self, order_id: OrderId, side: Side, quantity: int
    ) -> list[Trade]:
        """Trade against available liquidity and expire any unfilled quantity."""
        self._accept(order_id, side, quantity)
        return self._execute(order_id, side, None, quantity)

    def cancel_order(self, order_id: OrderId) -> int:
        """Remove a resting order and return its unfilled quantity."""
        side, price = self._locate(order_id)
        levels = self._levels(side)
        queue = levels[price]
        remaining = queue.pop(order_id)
        del self._active[order_id]
        if not queue:
            del levels[price]
        return remaining

    def modify_order(
        self,
        order_id: OrderId,
        *,
        price: int | None = None,
        quantity: int | None = None,
    ) -> list[Trade]:
        """Change the limit or remaining size of a resting order.

        Same-price reductions keep priority. A price change or size increase
        competes as a new arrival with the original ID and may execute now.
        """
        side, old_price = self._locate(order_id)
        if price is None and quantity is None:
            raise ValueError("provide a price or quantity")

        queue = self._levels(side)[old_price]
        remaining = queue[order_id]
        new_price = old_price if price is None else price
        new_size = remaining if quantity is None else quantity
        _check_positive("price", new_price)
        _check_positive("quantity", new_size)

        if new_price == old_price and new_size <= remaining:
            queue[order_id] = new_size
            return []

        # Validate everything before removing the original order.
        self.cancel_order(order_id)
        return self._execute(order_id, side, new_price, new_size)

    def _locate(self, order_id: OrderId) -> tuple[Side, int]:
        _check_id(order_id)
        if order_id not in self._active:
            raise KeyError(f"no resting order: {order_id!r}")
        return self._active[order_id]

    def _accept(self, order_id: OrderId, side: Side, quantity: int) -> None:
        _check_id(order_id)
        if order_id in self._seen_ids:
            raise ValueError(f"duplicate order_id: {order_id!r}")
        _check_side(side)
        _check_positive("quantity", quantity)
        self._seen_ids.add(order_id)

    def _execute(
        self, order_id: OrderId, side: Side, price: int | None, quantity: int
    ) -> list[Trade]:
        """Match a validated order. A market order has no price limit."""
        is_buy = side == "buy"
        opposite = self._asks if is_buy else self._bids
        remaining = quantity
        trades: list[Trade] = []

        while remaining > 0:
            best = self.best_ask if is_buy else self.best_bid
            if best is None:
                break
            if price is not None:
                if (is_buy and best > price) or (not is_buy and best < price):
                    break

            # Finish this price level before looking for the next best price.
            queue = opposite[best]
            while queue and remaining > 0:
                maker_id, available = next(iter(queue.items()))
                filled = min(remaining, available)
                trades.append(Trade(maker_id, order_id, best, filled))
                remaining -= filled
                if filled == available:
                    del queue[maker_id]
                    del self._active[maker_id]
                else:
                    # Replacing a value preserves its position in OrderedDict.
                    queue[maker_id] = available - filled

            if not queue:
                del opposite[best]

        if remaining > 0 and price is not None:
            own_side = self._levels(side)
            if price not in own_side:
                own_side[price] = OrderedDict()
            own_side[price][order_id] = remaining
            self._active[order_id] = side, price

        return trades
