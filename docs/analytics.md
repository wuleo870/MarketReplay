# How much does order size change execution cost?

This study reuses [the historical replay](replay.md) of a single Polymarket outcome token. It asks two questions. How far would an immediate order walk the displayed book? How does incomplete execution affect the comparison between buys and sells?

## Reproduce the study

From the project root, run `python -m marketreplay.analytics` after generating `data/sample/market.duckdb`. Open `data/analytics/report.html`. No network access or additional packages are required. The input database is opened read-only. Use a new output directory for a second experiment.

```sh
python -m marketreplay.analytics data/sample/market.duckdb \
  --sizes 25 250 2500 --output data/alternate-sizes
```

Sizes are distinct positive whole shares up to one billion. Fractional displayed sizes retain the source's millionth-share precision.

## Observed and reconstructed liquidity

[Liquidity SQL](../marketreplay/liquidity.sql) computes the best ask minus best bid, their midpoint, and the imbalance at the best prices. It measures each quote's duration **before** dropping invalid observations. Otherwise a valid quote would inherit time when the book was missing a side or crossed. The final event has zero duration. Between snapshots these quotes come from the reconstructed book, so capture and replay discrepancies can affect the time-weighted figure.

- Of 89,901 post-event quotes, 1,315 lacked a side and 67 were locked or crossed. Valid quotes covered 247.53 of 319.41 seconds. Their duration-weighted mean spread was 1.42¢ per share.
- Among 3,568 observed snapshots, 3,534 had both sides and a positive spread. Median spread was 1¢, its 95th percentile was 6¢ and median midprice was 33.5¢.
- The median quantity at the best five occupied bid prices combined was 2,202.17 shares. At the best five asks it was 1,985.49 shares. With fewer levels, all available levels count.
- For each snapshot, imbalance is (bid depth − ask depth) / (bid depth + ask depth). The mean five-level imbalance was −0.0377. Averaging signed ratios and comparing two marginal medians answer different questions.

The timeline groups eligible snapshots by receive time from the first post-seed quote. Each occupied bin shows median midprice, median spread, median five-level depth on each side and mean imbalance. Empty bins are shaded. One-second bins widen for windows over ten minutes. Neither the timeline nor the execution study interpolates missing snapshots.

## Simulated orders on observed snapshots

[Execution SQL](../marketreplay/execution.sql) walks both sides of each eligible **observed snapshot** for each size. This prevents reconstruction errors between snapshots from entering the execution experiment. Every scenario starts with fresh liquidity. One order cannot deplete another's book.

A market buy consumes asks from lowest to highest. A sell consumes bids from highest to lowest. The cumulative quantity ahead of each level determines how much can fill there. The calculation multiplies integer price and size units before division to obtain the volume-weighted average price (VWAP).

- Buy slippage is VWAP minus the initial ask. Sell slippage is the initial bid minus VWAP. A full fill at the best quote costs zero relative to that quote. Cost relative to the midpoint adds half the spread.
- Unfilled quantity expires. Completion rate counts full orders divided by attempts. Mean fill ratio averages the fraction of shares filled. The execution file keeps partial fills, while summary cost statistics include completed orders only.
- Each row below represents 3,534 buy attempts and 3,534 sell attempts. Costs are mean cents per share beyond the initial best quote. The last column restricts sells to the same snapshots as completed buys. Every simulated sell filled in this sample.

| Shares | Buy fills | Mean buy | Mean sell | Mean sell on paired snapshots |
| ---: | ---: | ---: | ---: | ---: |
| 10 | 3,534 | 0.05¢ | 0.06¢ | 0.06¢ |
| 100 | 3,534 | 0.47¢ | 0.55¢ | 0.55¢ |
| 500 | 3,534 | 1.44¢ | 1.68¢ | 1.68¢ |
| 1,000 | 3,528 | 2.28¢ | 2.60¢ | 2.60¢ |
| 5,000 | 3,468 | 6.81¢ | 7.49¢ | 7.33¢ |
| 10,000 | 3,282 | 10.59¢ | 12.67¢ | 10.57¢ |

![Mean slippage at 10,000 shares. Restricting both sides to 3,282 shared snapshots leaves buy slippage at 10.59 cents and reduces sell slippage from 12.67 to 10.57 cents.](figures/slippage.svg)

**Why the comparison changes.** At 10,000 shares, 252 buys filled partially. Comparing completed buys and sells therefore uses unequal groups. Across all completions the mean sell-minus-buy difference was +2.08¢. For the 3,282 snapshots that filled both sides it was −0.02¢. The paired estimate describes only snapshots with sufficient liquidity in both directions. It excludes the very cases in which a trader faces incomplete execution. Pairing is done separately for each size, so the sample can still change across sizes.

All 42,408 orders are hypothetical and reuse a short, serially correlated capture. No fees, latency, queue priority, hidden liquidity, replenishment or subsequent price response are modeled. The results cannot establish live execution costs or a persistent directional advantage.

## Inspect the exports

The [archived summaries](../results/historical/) contain the observed liquidity statistics and the full and paired execution estimates for all six sizes.

| File in the output directory | Contents |
| --- | --- |
| `dataset.csv` | Origin label, source attribution, asset, market and scale |
| `liquidity_summary.csv` | Observation counts, time coverage, spreads and depth |
| `time_buckets.csv` | Data points used in the timeline |
| `execution_summary.csv` | Completion, mean fraction of shares filled, slippage, midpoint costs and paired comparisons |
| `quote_metrics.parquet` | All post-seed quotes, including invalid statuses and durations |
| `snapshot_metrics.parquet` | Eligible snapshots with total and five-level depth, spread, midpoint and imbalance |
| `simulated_executions.parquet` | Individual scenarios keyed by sequence, order action and requested shares |

The following check reproduces the paired comparison from individual simulations.

```sh
python - <<'PY'
import duckdb
duckdb.sql("""
    WITH fills AS (
        SELECT * FROM 'data/analytics/simulated_executions.parquet'
        WHERE shares = 10000 AND full_fill
    )
    SELECT count(*) AS pairs, avg(b.slippage_cents) AS buy_mean,
           avg(s.slippage_cents) AS sell_mean
    FROM fills b JOIN fills s USING (seq)
    WHERE b.action = 'buy' AND s.action = 'sell'
""").show()
PY
```

Data adapted from [Polymarket L2 Order Book Capture (ithiria894)](https://huggingface.co/datasets/ithiria894/polymarket-l2-orderbook), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). MarketReplay filtered one token, reconstructed levels, calculated liquidity metrics and simulated immediate orders.
