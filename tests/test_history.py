"""Offline synthetic fixtures for the historical L2 pipeline."""

from hashlib import sha256
from io import BytesIO

import duckdb
import pytest

from marketreplay import sample
from marketreplay.history import build


def level(price, size):
    return {"price": price, "size": size}


def update(price, size, side="BUY", asset="A"):
    return {**level(price, size), "side": side, "asset_id": asset}


def inputs(folder, snapshots, changes):
    """Write synthetic source rows, including nested lists, with the feed's types."""
    books_file = folder / "books.parquet"
    changes_file = folder / "changes.parquet"
    with duckdb.connect() as db:
        db.execute("""
            CREATE TABLE books (
                market VARCHAR DEFAULT 'M', asset_id VARCHAR, recv_ts DOUBLE,
                ev_ts BIGINT, source_rowid BIGINT,
                bids STRUCT(price VARCHAR, size VARCHAR)[],
                asks STRUCT(price VARCHAR, size VARCHAR)[]
            );
            CREATE TABLE updates (
                market VARCHAR DEFAULT 'M', recv_ts DOUBLE, ev_ts BIGINT, source_rowid BIGINT,
                changes STRUCT(price VARCHAR, size VARCHAR, side VARCHAR, asset_id VARCHAR)[]
            )
        """)
        db.executemany(
            "INSERT INTO books(asset_id, recv_ts, ev_ts, source_rowid, bids, asks) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            snapshots,
        )
        if changes:
            db.executemany(
                "INSERT INTO updates(recv_ts, ev_ts, source_rowid, changes) VALUES (?, ?, ?, ?)",
                changes,
            )
        db.table("books").write_parquet(str(books_file))
        db.table("updates").write_parquet(str(changes_file))
    return books_file, changes_file


def test_replay_preserves_clock_order_and_compares_before_reset(tmp_path):
    # Unsorted input, unrelated tokens, conflicting exchange times and receive ties.
    # Seed -> overwrite twice -> delete ask -> exact -> mismatch -> exact -> tail.
    old = level("0.25", "2")
    new = level("0.25", "7.000001")
    files = inputs(
        tmp_path,
        [
            ("A", 6, 92, 4, [], []),
            ("A", 2, 90, 1, [old], [level("0.52", "3")]),
            ("B", 3, 91, 7, [old], []),
            ("A", 4, 91, 2, [new], []),
            ("A", 5, 91, 3, [], []),
        ],
        [
            (2, 80, 7, [update("0.52", "0", "SELL")]),
            (
                2,
                89,
                6,
                [
                    update("0.5", "8", asset="B"),
                    update("0.25", "4"),
                    update("0.25", "7.000001"),
                ],
            ),
            (1, 70, 5, [update("0.1", "2")]),
            (7, 93, 8, [update("0.35", "1")]),
        ],
    )
    run = tmp_path / "run"
    report = build(*files, "A", run, origin="synthetic")
    assert report == {
        "origin": "synthetic",
        "events": 9,
        "snapshots": 4,
        "updates": 5,
        "unseeded_updates": 1,
        "trailing_updates": 1,
        "comparisons": 3,
        "exact_matches": 2,
        "mismatches": 1,
        "exact_pct": 66.67,
        "levels_compared": 2,
        "different_levels": 1,
    }
    assert not list(run.glob("*.wal"))
    with duckdb.connect(str(run / "market.duckdb"), read_only=True) as db:
        assert db.sql(
            "SELECT seq, item FROM events WHERE recv_ts=2 ORDER BY seq"
        ).fetchall() == [(2, 0), (3, 2), (4, 3), (5, 1)]
        assert db.sql("FROM differences").fetchall() == [
            (7, "buy", 250000, 7000001, None)
        ]
        assert db.sql("SELECT min(seq) FROM quotes").fetchone() == (2,)
        assert db.sql("FROM quotes WHERE seq=5").fetchone() == (
            5,
            250000,
            7000001,
            None,
            None,
        )
        assert db.sql("FROM quotes WHERE seq=7").fetchone() == (
            7,
            None,
            None,
            None,
            None,
        )
        assert db.sql("SELECT updates FROM comparisons ORDER BY seq").fetchall() == [
            (3,),
            (0,),
            (0,),
        ]
        for table in (
            "events",
            "levels",
            "quotes",
            "comparisons",
            "differences",
            "dataset",
        ):
            path = str(run / f"{table}.parquet")
            left = f"FROM {table} EXCEPT ALL FROM read_parquet(?)"
            right = f"FROM read_parquet(?) EXCEPT ALL FROM {table}"
            assert not db.execute(left, [path]).fetchall()
            assert not db.execute(right, [path]).fetchall()


def test_no_followup_snapshot_means_no_match_rate(tmp_path):
    files = inputs(tmp_path, [("A", 1, 1, 1, [], [])], [])
    run = tmp_path / "run"
    summary = build(*files, "A", run)
    assert summary["origin"] == "unverified"
    assert summary["comparisons"] == 0
    assert summary["exact_pct"] is None
    with pytest.raises(FileExistsError):
        build(*files, "A", run)


@pytest.mark.parametrize(
    "invalid",
    [
        update("0.1", "-1"),
        update("0.2000001", "4"),
        update("0", "2"),
        update("0.5", "1", "UNKNOWN"),
        update("1.01", "0"),
        update("0.1", "NaN"),
    ],
)
def test_bad_level_is_rejected_without_publishing_partial_run(tmp_path, invalid):
    files = inputs(tmp_path, [("A", 1, 1, 1, [], [])], [(2, 2, 2, [invalid])])
    run = tmp_path / "bad"
    with pytest.raises(duckdb.Error):
        build(*files, "A", run)
    assert not run.exists()


@pytest.mark.parametrize(
    "bids", [[level("0.5", "1"), level("0.50", "3")], [level("0.7", "0")], None]
)
def test_invalid_snapshot_cannot_seed_book(tmp_path, bids):
    files = inputs(tmp_path, [("A", 1, 1, 1, bids, [])], [])
    with pytest.raises(duckdb.Error):
        build(*files, "A", tmp_path / "bad")


def test_no_initial_snapshot_for_asset(tmp_path):
    files = inputs(
        tmp_path, [("B", 1, 1, 1, [], [])], [(2, 2, 1, [update("0.1", "3")])]
    )
    with pytest.raises(duckdb.Error, match="No snapshot"):
        build(*files, "A", tmp_path / "bad")


def test_download_verifies_bytes_and_does_not_trust_cached_data(tmp_path, monkeypatch):
    content = b"synthetic fixture"
    monkeypatch.setitem(sample.DIGESTS, "books", sha256(content).hexdigest())
    monkeypatch.setattr(sample, "urlopen", lambda url, timeout: BytesIO(content))
    path = sample.sample_file(tmp_path, "books")
    assert path.read_bytes() == content
    path.write_bytes(b"corrupted")
    with pytest.raises(ValueError, match="Checksum"):
        sample.sample_file(tmp_path, "books")


def test_discrepancy_classification_and_resynchronization(tmp_path):
    first = [level("0.2", "1"), level("0.3", "2")]
    later = [level("0.2", "4"), level("0.4", "3")]
    files = inputs(
        tmp_path,
        [
            ("A", 1, 1, 1, first, []),
            ("A", 2, 2, 2, later, []),
            ("A", 3, 3, 3, later, []),
        ],
        [],
    )
    run = tmp_path / "run"
    result = build(*files, "A", run, origin="synthetic")
    assert (result["exact_matches"], result["mismatches"]) == (1, 1)
    with duckdb.connect(str(run / "market.duckdb"), read_only=True) as db:
        assert db.sql("FROM differences ORDER BY price_ticks").fetchall() == [
            (2, "buy", 200000, 1000000, 4000000),
            (2, "buy", 300000, 2000000, None),
            (2, "buy", 400000, None, 3000000),
        ]
