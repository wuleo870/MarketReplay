"""Reconstruct observed Level 2 liquidity. No orders are matched or simulated."""

import csv
from itertools import groupby
from operator import itemgetter
from pathlib import Path
from tempfile import TemporaryDirectory


def _events(db):
    # LEFT JOIN preserves snapshots with no visible levels on either side.
    cursor = db.execute("""
        SELECT seq, kind, side, price_ticks, size_units
        FROM events LEFT JOIN levels USING (seq)
        ORDER BY seq, side, price_ticks
    """)
    while batch := cursor.fetchmany(8192):
        yield from batch


def _reconstruct(db, quotes, comparisons, differences):
    """Compare a reconstructed book before each replacement from the feed."""
    book = {"buy": {}, "sell": {}}
    previous_snapshot = None
    updates = 0

    for (seq, kind), rows in groupby(_events(db), key=itemgetter(0, 1)):
        if kind == "snapshot":
            observed = {"buy": {}, "sell": {}}
            for _, _, side, price, size in rows:
                if side is not None:
                    observed[side][price] = size

            if previous_snapshot is not None:
                different = 0
                compared = 0
                for side in ("buy", "sell"):
                    predicted, reported = book[side], observed[side]
                    prices = predicted.keys() | reported.keys()
                    compared += len(prices)
                    for price in sorted(prices):
                        prior = predicted.get(price)
                        current = reported.get(price)
                        if prior != current:
                            different += 1
                            differences.writerow((seq, side, price, prior, current))
                comparisons.writerow(
                    (seq, previous_snapshot, updates, compared, different)
                )

            book = observed
            previous_snapshot = seq
            updates = 0
        elif previous_snapshot is None:
            # A partial stream cannot tell us what was resting before it began.
            continue
        else:
            for _, _, side, price, size in rows:
                if size == 0:
                    book[side].pop(price, None)
                else:
                    book[side][price] = size
            # Each change in a source message has its own sequence number.
            updates += 1

        bid = max(book["buy"], default=None)
        ask = min(book["sell"], default=None)
        quotes.writerow((seq, bid, book["buy"].get(bid), ask, book["sell"].get(ask)))


def replay(db, workdir: Path) -> None:
    """Stream results to disk for bulk loading without retaining all quotes."""
    db.execute("""
        CREATE TABLE quotes (
            seq BIGINT, bid_ticks INTEGER, bid_units BIGINT, ask_ticks INTEGER, ask_units BIGINT
        );
        CREATE TABLE comparisons (
            seq BIGINT, previous_seq BIGINT, updates BIGINT, levels_compared BIGINT,
            different_levels BIGINT
        );
        CREATE TABLE differences (
            seq BIGINT, side VARCHAR, price_ticks INTEGER,
            replayed_units BIGINT, observed_units BIGINT
        )
    """)
    with TemporaryDirectory(dir=workdir) as tmp:
        paths = [Path(tmp) / name for name in ("quotes", "comparisons", "differences")]
        with (
            paths[0].open("w", newline="") as quotes,
            paths[1].open("w", newline="") as comparisons,
            paths[2].open("w", newline="") as differences,
        ):
            _reconstruct(
                db, csv.writer(quotes), csv.writer(comparisons), csv.writer(differences)
            )
        for path in paths:
            if path.stat().st_size:
                db.execute(
                    f"COPY {path.name} FROM ? (FORMAT CSV, HEADER FALSE)", [str(path)]
                )
