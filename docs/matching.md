# Price-time matching

## A queue after a size increase

Two sellers join at 100 ticks. When A increases its order, it moves behind B. The next buyer fills B first.

```pycon
>>> from marketreplay.order_book import OrderBook
>>> book = OrderBook()
>>> book.add_limit_order("A", "sell", 100, 3)
[]
>>> book.add_limit_order("B", "sell", 100, 2)
[]
>>> book.modify_order("A", quantity=4)
[]
>>> book.depth("sell")
[(100, 6)]
>>> book.add_market_order("C", "buy", 3)
[Trade(maker_id='B', taker_id='C', price=100, quantity=2), Trade(maker_id='A', taker_id='C', price=100, quantity=1)]
>>> book.add_limit_order("D", "buy", 98, 5)
[]
>>> book.best_bid, book.best_ask, book.spread
(98, 100, 2)
>>> book.cancel_order("A")
3
>>> book.best_bid, book.best_ask, book.spread
(98, None, None)

```

## Matching rules

The best price wins, then the earliest arrival at that price. A buy can take any ask at or below its limit. A sell can take any bid at or above its limit. Each trade executes at the resting maker's price. Partial fills preserve the maker's place in line.

| Operation | Result |
| --- | --- |
| `add_limit_order(order_id, side, price, quantity)` | Returns trades in execution order. Unfilled quantity rests at the original limit. |
| `add_market_order(order_id, side, quantity)` | Returns available fills. Unfilled quantity expires immediately, including when there is no liquidity. |
| `cancel_order(order_id)` | Removes the resting order and returns its remaining quantity. |
| `modify_order(order_id, *, price=None, quantity=None)` | Changes the limit, remaining quantity, or both. Returns any trades caused by the change. |
| `best_bid`, `best_ask`, `spread` | Prices and spread in ticks. A missing quote is `None`. Spread requires both sides. |
| `depth(side, levels=None)` | Returns a snapshot of (price, total quantity) pairs, best price first. An optional positive level count limits the result. |

**Modification policy.** Quantity means the new remaining size, even after partial fills. An unchanged price and equal or smaller size keep the original priority. Any price change or increase in remaining size receives fresh priority under the same ID and may execute immediately. Omitted fields keep their previous values. Use cancellation to remove the order.

**Inputs.** Side is `"buy"` or `"sell"`. Price and quantity are positive integers. An ID can be an integer or a nonblank string. Accepted IDs stay reserved across both sides for the lifetime of the book, even after cancellation, expiry or a complete fill. Invalid submissions raise `ValueError` before mutation. Cancelling or modifying an inactive ID raises `KeyError`.

**Trade records.** Each call returns its own list of immutable `Trade(maker_id, taker_id, price, quantity)` records when it can match. Retain the returned trades for a complete history. To find an unfilled market quantity, subtract the sum of the fill quantities from the submitted quantity.

## Implementation and limits

[OrderBook](../marketreplay/order_book.py) keeps a dictionary of price levels per side. Each level uses an `OrderedDict` to preserve FIFO order and support deletion by ID. A separate index maps each live ID to its side and price. A deque would require a linear search to cancel an order in the middle of the queue.

- Insertion at a known level, ID lookup and cancellation take O(1) on average. Remembering accepted IDs takes space proportional to total accepted submissions.
- Best-price lookup scans the price keys. With P price levels on the opposite side, a sweep through all levels can cost O(P² + F) for F fills.
- Full depth sorts P prices and sums N resting quantities on one side in O(P log P + N) time.

The book processes events in call order. It models one continuous, visible market with no fees, hidden liquidity or network latency. The matching tests use synthetic inputs. No matching engine order is inserted into the historical feed.

## Reproduce the checks

Run `python -m doctest docs/matching.md` for the example and `python -m pytest -q` for the complete suite. See the [C++ comparison](comparison.md) for cross-language checks.

- Focused tests cover [limit orders](../tests/test_order_book.py), [market orders](../tests/test_market_orders.py), [cancellations and modifications](../tests/test_order_changes.py) and [depth and spread](../tests/test_depth.py).
- [Small books](../tests/test_small_books.py) compares 20,736 four-order streams against a model that tracks each unit individually. The grid spans two sides, three prices and two sizes.
- [Mixed events](../tests/test_mixed_events.py) compares 500 events per seed against a flat, arrival-ordered collection sorted at match time. It checks trades, cancellations, quotes, depth, positive quantities, uncrossed prices, queues and ID indexes after each event. Run `python -m pytest -q 'tests/test_mixed_events.py::test_mixed_events[121]'` to replay one seed.

[Replay tests](../tests/test_history.py) build small synthetic Parquet files locally to check ordering, precision, seeding, mismatches, recovery and export consistency.
