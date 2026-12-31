"""Compare SQL snapshot sweeps with the Python market-order engine."""

from itertools import product
from pathlib import Path

import duckdb
import pytest

from marketreplay.order_book import OrderBook

SQL = Path(__file__).resolve().parents[1] / "marketreplay"
SHARE = 1_000_000
CENT = 10_000


def test_sql_market_orders_match_python():
    # Unsorted, asymmetric depth. Selling 100 exactly exhausts the bids.
    levels = [
        ("buy", 450_000, 45 * SHARE),
        ("sell", 545_000, 33_125_000),
        ("sell", 505_000, 20_500_000),
        ("buy", 490_000, 10 * SHARE),
        ("sell", 512_500, 129_250_000),
        ("buy", 480_000, 45 * SHARE),
    ]
    sizes = [10, 100, 500]
    with duckdb.connect() as db:
        db.execute("""
            CREATE TEMP TABLE events AS
                SELECT 1 AS seq, 'snapshot' AS kind, 1.0::DOUBLE AS recv_ts;
            CREATE TEMP TABLE levels (
                seq INTEGER, side VARCHAR, price_ticks BIGINT, size_units BIGINT
            );
            CREATE TEMP TABLE quotes AS
                SELECT 1 AS seq, 490000 AS bid_ticks, 505000 AS ask_ticks,
                       10000000 AS bid_units, 20500000 AS ask_units;
        """)
        db.executemany("INSERT INTO levels VALUES (1, ?, ?, ?)", levels)
        db.execute("SET VARIABLE sizes = ?", [sizes])
        db.execute((SQL / "liquidity.sql").read_text())
        db.execute((SQL / "execution.sql").read_text())
        rows = db.execute("""
            SELECT action, shares, filled_shares, full_fill, levels_used,
                   touch_cents, vwap_cents, slippage_cents, cost_vs_mid_cents
            FROM simulated_executions ORDER BY action, shares
        """).fetchall()

    assert [row[:2] for row in rows] == list(product(("buy", "sell"), sizes))
    for action, shares, filled, full, used, touch, vwap, slip, cost in rows:
        book = OrderBook()
        for order_id, (side, price, size) in enumerate(levels):
            book.add_limit_order(order_id, side, price, size)
        best = book.best_ask if action == "buy" else book.best_bid
        mid = (book.best_bid + book.best_ask) / 2
        trades = book.add_market_order("sweep", action, shares * SHARE)
        units = sum(t.quantity for t in trades)
        average = sum(t.price * t.quantity for t in trades) / units
        sign = 1 if action == "buy" else -1

        assert filled == units / SHARE
        assert full == (units == shares * SHARE)
        assert used == len({t.price for t in trades})
        assert touch == best / CENT
        assert vwap == pytest.approx(average / CENT)
        assert slip == pytest.approx(sign * (average - best) / CENT)
        assert cost == pytest.approx(sign * (average - mid) / CENT)
