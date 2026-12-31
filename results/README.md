# Evidence behind the figures

This directory keeps compact measurements from three experiments. Local commands write to `data/`, so a new run leaves this record intact.

## Apple M3 comparison

[m3-comparison.csv](m3-comparison.csv) contains the 45 rows printed by `python -m marketreplay.compare` on a 2024 MacBook Air M3 (ARM64). The reported environment used Python 3.12.14 and Apple Clang 21.0.0. Each row summarizes five trials. The input traces came from the default Python benchmark.

The CSV preserves the precision of the terminal output. Message rates are rounded to integers, rates relative to Python to two decimals, and median trial p99 latency to three decimals in **microseconds**. Only the summary is archived here. Trial ranges for this Mac run are unavailable in this repository. The [posting figure](../docs/figures/posting.svg) uses the 100,000-message rows.

## Linux Cloud measurements

- [Python baseline](cloud/benchmarks/) contains a separate Python-only experiment. Its [environment](cloud/benchmarks/environment.json) records the workload seed, Python build, machine and source digests.
- [Engine comparison](cloud/comparison/) contains the [verification log](cloud/comparison/verified.csv), [225 timed trials](cloud/comparison/trials.csv), [summary](cloud/comparison/summary.csv) and [environment](cloud/comparison/environment.json). Latencies here are in **nanoseconds**. The comparison seed controls the schedule. Both C++ speedups use the Python timings collected in this same experiment.

Run `python -m pytest -q tests/test_results.py` to regenerate all 15 input hashes, recompute the comparison medians and check the Mac ratios. Elapsed times vary with the host and workload. [Methods and scope](../docs/comparison.md) explain the timing boundaries.

## Historical observations and hypothetical execution

[Dataset identity](historical/dataset.csv) identifies the source capture and token. [Replay counts](historical/replay_summary.csv) come from the DuckDB `summary` view. [Liquidity](historical/liquidity_summary.csv) and [execution summaries](historical/execution_summary.csv) come from the default analytics run. The [slippage figure](../docs/figures/slippage.svg) uses the 10,000-share buy and sell rows. Its paired means restrict both sides to the same snapshots with enough visible depth.

Rebuild the data using the [replay](../docs/replay.md) and [analytics](../docs/analytics.md) instructions. Compare the counts and costs at the displayed precision. The last digits of floating-point aggregates can vary. Run `python scripts/figures.py` to redraw both SVGs from the archived CSVs, or pass `--check` to verify them without writing.

Derived from [Polymarket L2 Order Book Capture by ithiria894](https://huggingface.co/datasets/ithiria894/polymarket-l2-orderbook/tree/16f1ba8d8073d4eba275d75d71d81392d3e9e7c7/sample), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). MarketReplay filtered the source to one outcome token, normalized and replayed prices and sizes, computed liquidity measures and simulated orders.
