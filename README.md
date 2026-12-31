# MarketReplay

MarketReplay matches limit and market orders in Python and C++17, reconstructs historical Level 2 books with DuckDB, and simulates the cost of trading against displayed liquidity.

## How much does the price index matter?

Even a limit order that never trades must check the best opposing price. A hash table can find a known price quickly, but finding the best one requires scanning the occupied prices. An ordered map keeps the best price at one end.

![Apple M3 throughput in millions of messages per second. At 8 prices per side, the C++ map and scan reached 13.96 and 14.22. At 256 prices they reached 11.18 and 1.55.](docs/figures/posting.svg)

Both C++ variants use the same matching code. Before timing, both matched Python on **558,072 synthetic messages** across 15 traces, including setup. The small gap at eight prices does not establish a reliable winner. [See the experiment, Mac results and separate Linux trials](docs/comparison.md).

## What can a historical book tell us?

- **Replay accuracy.** On one Polymarket token, updates reproduced **3,359 of 3,567** subsequent snapshots exactly (94.17%). The replay records each discrepancy before resetting to the observation. [Inspect the 208 mismatches](docs/replay.md).
- **Execution costs.** At 10,000 shares, 252 hypothetical buys filled only partially. Mean sell slippage fell from **12.67¢ to 10.57¢ per share** when the comparison used only snapshots that could fill both sides. [See the paired analysis](docs/analytics.md).

The simulation resets liquidity for each order using an observed snapshot. This five-minute sample cannot establish live execution quality. It omits fees, latency, hidden liquidity and market response.

## Run locally

From the repository root, use Python 3.12 and a C++17 compiler such as Apple Clang or GCC. Set `CXX` to the compiler executable if needed. The tests run offline after installation. Without a compiler, pytest skips native checks and the engine comparison is unavailable.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q
python -m doctest README.md docs/matching.md
python scripts/figures.py --check
```

If you already have an active Python 3.12 environment, skip the first two lines. Run either experiment below in order. Each protects existing outputs. Use fresh paths for repeats as shown in the linked guides.

### Synthetic matching and performance

```sh
python -m marketreplay.benchmark
python -m marketreplay.compare
```

Open `data/benchmarks/report.html` for Python latency, throughput and peak allocations. Open `data/comparison/report.html` for all three engines on identical inputs.

### Historical replay and execution

```sh
python -m marketreplay.history sample
python -m marketreplay.analytics
```

The first run downloads about 180 MB of checksum-verified data. Inspect the DuckDB database and Parquet tables in `data/sample/`. Open `data/analytics/report.html` to compare order sizes, fill rates and slippage.

## Implementation and evidence

[Matching rules and worked example](docs/matching.md) · [Python benchmarks](docs/benchmarks.md) · [C++ comparison](docs/comparison.md) · [Replay SQL and provenance](docs/replay.md) · [Execution SQL and results](docs/analytics.md) · [Archived measurements](results/README.md)

Historical data adapted from [Polymarket L2 Order Book Capture by ithiria894](https://huggingface.co/datasets/ithiria894/polymarket-l2-orderbook), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). MarketReplay filters one outcome token, normalizes price levels, reconstructs quotes and simulates immediate orders.
