# Can the observed updates reproduce the next snapshot?

The historical pipeline follows one outcome token in a public Level 2 capture. It reconstructs aggregate quantities at each price. The matching simulator never enters the historical event stream.

## Data and attribution

[Polymarket L2 Order Book Capture (ithiria894)](https://huggingface.co/datasets/ithiria894/polymarket-l2-orderbook/tree/16f1ba8d8073d4eba275d75d71d81392d3e9e7c7/sample) is published under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The sample hour starts July 14, 2026 at 12:00 UTC. MarketReplay filters the source to one token, expands update lists, normalizes units and reconstructs book states. The resulting tables include computed quotes, comparisons and differences. Credit the original creator and describe modifications when sharing them.

The [download code](../marketreplay/sample.py) pins the publisher revision, filenames and SHA-256 digests for the snapshots and price changes. Trade prints are unnecessary for this check. The default token has the most snapshots in the books file, with ties broken by ascending asset ID. Selection used snapshot count before measuring agreement.

```text
39540953758353365571210002457628064462142011276683976789661774341727021661957
```

LOBSTER was considered for equity data. Its [trial and sample terms](https://lobsterdata.com/terms/trial-and-sample-data) restrict publishing derived results. This project includes no LOBSTER data or results.

## Reproduction

Run from the project root after installing `requirements.txt`.

```sh
python -m marketreplay.history sample
```

The first run fetches about 180 MB. The downloader rechecks cached bytes on later runs. Use `--asset TOKEN` to select another token and `--output data/another-run` for a new directory. For a compatible local pair from one capture, run the following with the actual paths and asset ID.

```sh
python -m marketreplay.history local books.parquet price_changes.parquet \
  --asset TOKEN --origin historical --output data/local-run
```

The local command defaults to `unverified`. Set `--origin synthetic` for generated data. Each input needs a market ID, receive time in epoch seconds (`recv_ts`), exchange time in epoch milliseconds (`ev_ts`) and a source row ID unique within that table. Books also need `asset_id` and two lists, `bids` and `asks`, of price and size strings. An empty list represents an empty side. Each entry in `changes` carries its own asset ID, side (BUY or SELL), price and new absolute size. Use one capture per run.

## Replay and comparison

1. [Normalize](../marketreplay/normalize.sql) the token's snapshots and individual changes. Sort by receive time following the [publisher's reconstruction instructions](https://huggingface.co/datasets/ithiria894/polymarket-l2-orderbook/blob/16f1ba8d8073d4eba275d75d71d81392d3e9e7c7/README.md). For ties, process snapshots first, then each table's original row order and each message's list order. This deterministic convention cannot resolve true cross-table ordering. The default token had no receive-time ties. Its exchange timestamp moved backwards 77 times in receive order.
2. Start from the first snapshot. Retain earlier updates as events but skip them for reconstruction because the initial depth is unknown. Reject an asset without any snapshot.
3. [Replay](../marketreplay/replay.py) each change by replacing the absolute quantity at that side and price. Zero deletes the level. A change cannot identify an individual cancellation, execution or queue position.
4. Before each subsequent snapshot, compare every side and price present in either state. An exact checkpoint requires identical prices and sizes on both sides. Record all differences, then replace the entire book with the snapshot. This bounds the effect of a discrepancy to one interval.
5. Record the post-event best quotes. After a snapshot these are the observed quotes. Between snapshots they are reconstructed. Updates after the final snapshot have no later validation point.

Prices and sizes are stored as integer millionths of one price unit and one share respectively. This storage scale preserves decimal strings up to six places. It does not imply a venue tick rule. More precise inputs are rejected. Timestamps retain their source types.

## Results for the default token

The selected token spans roughly 12:35:50 through 12:41:09 UTC within the source hour. The [replay summary](../results/historical/replay_summary.csv) covers that interval only.

| Measurement | Result |
| --- | ---: |
| Total events | 89,901 |
| Snapshots including the initial seed | 3,568 |
| Individual price-level changes | 86,333 |
| Updates before the seed / after the last snapshot | 0 / 7 |
| Exactly matching checkpoints | 3,359 of 3,567 (94.17%) |
| Checkpoints with any difference | 208 |
| Differing side-price pairs across checkpoints | 696 of 344,793 |
| Size disagreement / missing from replay / extra in replay | 635 / 31 / 30 |

Six of 14 intervals with no intervening updates still had different snapshots. One example of a size mismatch occurs at sequence 4. The reconstructed bid at 0.22 contains 721.5 shares and the new snapshot reports 716.5. The comparison records the five-share difference before resetting.

The capture alone cannot establish whether a difference comes from missing messages, event timing, feed semantics or reconstruction assumptions. The result measures agreement between recorded observations. It cannot verify hidden liquidity, depth beyond the feed, order priority or simulated executions. The 67 post-event quotes where the bid met or exceeded the ask are retained for inspection.

## Inspect the results

Every run writes `market.duckdb`, plus one Zstandard-compressed Parquet file per table. Join on `seq` within a run and explicitly order by it. The database also contains a [summary view](../marketreplay/summary.sql).

| Table | Contents |
| --- | --- |
| `dataset` | Origin label, asset, market, units and source credit |
| `events` | Receive and exchange clocks, event kind, sequence, source row and list position |
| `levels` | Snapshot levels or a single absolute change. Empty snapshots have zero level rows. |
| `quotes` | Reconstructed or observed best bid and ask, including size. Missing sides are NULL. |
| `comparisons` | Previous and current checkpoint, intervening change count, union size and difference count |
| `differences` | Side, price, replayed size and observed size. NULL means absent. |

Run these queries from the project root after generating the sample.

```sh
python - <<'PY'
import duckdb
with duckdb.connect("data/sample/market.duckdb", read_only=True) as db:
    db.sql("SELECT * FROM summary").show()
    db.sql("""
        SELECT e.seq, e.source_rowid, c.updates, d.side,
               d.price_ticks / 1e6 AS price,
               d.replayed_units / 1e6 AS replayed,
               d.observed_units / 1e6 AS observed
        FROM differences d
        JOIN events e USING (seq)
        JOIN comparisons c USING (seq)
        ORDER BY e.seq, d.side, d.price_ticks LIMIT 10
    """).show()
PY
```
