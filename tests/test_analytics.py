"""Offline fixtures with gaps, an invalid quote and unequal snapshot liquidity."""

from pathlib import Path

import duckdb
import pytest

from marketreplay.analytics import analyze, calculate


@pytest.fixture
def market(tmp_path) -> Path:
    path = tmp_path / "market.duckdb"
    with duckdb.connect(str(path)) as db:
        db.execute("""
            CREATE TABLE dataset AS SELECT 'synthetic' AS origin, 'A' AS asset_id,
                'M' AS market, 1000000 AS units_per_one, 'test' AS source;
            CREATE TABLE events(seq INT, recv_ts DOUBLE, kind VARCHAR);
            INSERT INTO events VALUES
                (1, 0, 'snapshot'), (2, 1, 'update'), (3, 4, 'snapshot'),
                (4, 9, 'snapshot'), (5, 10, 'snapshot');
            CREATE TABLE quotes(seq INT, bid_ticks INT, ask_ticks INT,
                                bid_units BIGINT, ask_units BIGINT);
            INSERT INTO quotes VALUES
                (1, 400000, 420000, 3000000, 1000000),
                (2, 400000, 440000, 3000000, 3000000),
                (3, 400000, NULL, 3000000, NULL),
                (4, 440000, 440000, 3000000, 1000000),
                (5, 400000, 410000, 1000000, 1000000);
            CREATE TABLE levels(seq INT, side VARCHAR, price_ticks INT, size_units BIGINT);
            INSERT INTO levels VALUES
                (1, 'buy', 400000, 3000000), (1, 'sell', 420000, 1000000),
                (1, 'sell', 440000, 1000000), (3, 'buy', 400000, 3000000),
                (4, 'buy', 440000, 3000000), (4, 'sell', 440000, 1000000),
                (5, 'buy', 400000, 1000000), (5, 'sell', 410000, 1000000);
        """)
    return path


def test_holding_period_ends_at_invalid_quote_and_last_quote_has_no_duration(market):
    with duckdb.connect(str(market), read_only=True) as db:
        result = calculate(db, [2])
        stats = result["summary"]
        assert stats["valid_seconds"] == 4
        assert stats["total_seconds"] == 10
        assert stats["time_mean_spread_cents"] == (2 * 1 + 4 * 3) / 4
        assert stats["event_mean_spread_cents"] == pytest.approx(7 / 3)
        assert stats["usable_snapshots"] == 2
        assert stats["missing_quotes"] == stats["locked_or_crossed"] == 1
        assert [row["bin"] for row in result["timeline"]] == [0, 10]
        assert db.sql("""
            SELECT seq, mid_cents, spread_cents, touch_imbalance, imbalance5
            FROM snapshot_metrics ORDER BY seq
        """).fetchall() == [(1, 41, 2, 0.5, 0.2), (5, 40.5, 1, 0, 0)]


def test_partial_fills_are_counted_but_excluded_from_full_order_cost(market):
    with duckdb.connect(str(market), read_only=True) as db:
        result = calculate(db, [2, 5])
        buy, sell, large_buy, _ = result["executions"]
        assert buy["attempts"] == 2 and buy["complete"] == buy["partial"] == 1
        assert buy["completion_rate"] == 0.5 and buy["mean_fill_ratio"] == 0.75
        assert buy["mean_cents"] == buy["median_cents"] == buy["p95_cents"] == 1
        assert buy["mean_cost_vs_mid_cents"] == 2
        assert sell["mean_cents"] == 0
        assert large_buy["mean_cents"] is None
        assert large_buy["completion_rate"] == 0
        assert db.sql("SELECT count(*) FROM simulated_executions").fetchone() == (8,)


def test_five_level_cutoff_and_total_depth(market):
    with duckdb.connect(str(market)) as db:
        db.execute("""
            INSERT INTO levels SELECT 1, 'buy', 400000 - i * 10000, 1000000
            FROM range(1, 6) t(i)
        """)
        calculate(db, [1])
        assert db.sql("""
            SELECT bid5_shares, bid_shares, ask5_shares FROM snapshot_metrics WHERE seq=1
        """).fetchone() == (7, 8, 2)


@pytest.mark.parametrize("sizes", [[], [0], [-1], [True], [1.5], [2, 2], [10**10]])
def test_invalid_sizes_do_not_publish_output(market, tmp_path, sizes):
    output = tmp_path / "report"
    with pytest.raises(ValueError):
        analyze(market, output, sizes)
    assert not output.exists()


def test_no_two_sided_snapshots(market):
    with duckdb.connect(str(market)) as db:
        db.execute("UPDATE quotes SET ask_ticks=NULL WHERE seq IN (1,5)")
        with pytest.raises(ValueError, match="No snapshots"):
            calculate(db)


def test_no_duration_preserves_snapshot_statistics(market):
    with duckdb.connect(str(market)) as db:
        db.execute("UPDATE events SET recv_ts=0")
        report = calculate(db)
        assert report["summary"]["time_mean_spread_cents"] is None
        assert len(report["timeline"]) == 1
        assert report["timeline"][0]["observations"] == 2


def test_common_snapshots_remove_unmatched_fills(market):
    with duckdb.connect(str(market)) as db:
        # A second bid lets sells fill at a worse price on snapshot 5.
        # The buy remains partial there, so only snapshot 1 is paired.
        db.execute("INSERT INTO levels VALUES (5, 'buy', 300000, 1000000)")
        buy, sell = calculate(db, [2])["executions"]
        assert sell["complete"] == 2 and buy["complete"] == 1
        assert sell["paired_complete"] == buy["paired_complete"] == 1
        assert sell["mean_cents"] == 2.5
        assert sell["paired_mean_cents"] == 0
        assert buy["paired_mean_cents"] == 1


def test_export_is_read_only_self_contained_and_safe_to_rerun(market, tmp_path):
    with duckdb.connect(str(market)) as db:
        db.execute("UPDATE dataset SET source = '</script><script>test</script>'")
    original = market.read_bytes()
    run = tmp_path / "study"
    analyze(market, run, [1, 5])
    html = (run / "report.html").read_text()
    assert "__REPORT_DATA__" not in html and '"origin":"synthetic"' in html
    assert "<script>test</script>" not in html
    assert market.read_bytes() == original
    with duckdb.connect() as db:
        for table, count in (
            ("quote_metrics", 5),
            ("snapshot_metrics", 2),
            ("simulated_executions", 8),
        ):
            assert db.read_parquet(str(run / f"{table}.parquet")).count(
                "*"
            ).fetchone() == (count,)
        assert db.read_csv(str(run / "execution_summary.csv")).count(
            "*"
        ).fetchone() == (4,)
    with pytest.raises(FileExistsError):
        analyze(market, run)
    assert (run / "report.html").read_text() == html
