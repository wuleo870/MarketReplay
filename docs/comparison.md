# Price indexing in the Python and C++ matching engines

**Question.** Does maintaining prices in sorted order pay for itself when a limit order must check the best opposing quote? Compare two native versions that share the same matching code. Use the Python book as the behavioral reference.

## Reproduce the experiment

Use Python 3.12 and a C++17 compiler. Apple Clang from Xcode Command Line Tools or GCC with its standard library works with this build command. The runner uses `c++` by default. Set `CXX` to another compiler executable if needed.

From the project root, run `python -m pytest -q`. This compiles and runs native tests when a compiler is available. The comparison itself always requires a compiler. Reuse the existing traces in `data/benchmarks/` if available. Otherwise generate them once with `python -m marketreplay.benchmark`.

```sh
python -m marketreplay.compare
```

Open `data/comparison/report.html`. For a repeat with an existing set of traces, use a fresh output directory.

```sh
python -m marketreplay.compare --baseline data/benchmarks \
  --output data/second-comparison --trials 5 --seed 42
```

The comparison seed only shuffles the timing schedule. The input bytes come directly from the selected benchmark directory. The runner builds the native binary in a temporary directory with `-std=c++17 -O3 -Wall -Wextra -pedantic`. It requires no binding generator or external C++ library.

## What changes across engines

| Engine | Price index | Best price | Locate or create a price level |
| --- | --- | --- | --- |
| Python | Dictionary | O(P) scan | O(1) average |
| C++ hash scan | `std::unordered_map` | O(P) scan | O(1) average |
| C++ ordered map | `std::map` | O(1) amortized at either end | O(log P) |

P counts occupied prices on one side. Both native engines use a linked FIFO queue per level and a hash table from order IDs to queue locations. Removing a known queue node takes constant time. Locating its price level still pays the index lookup cost. When an order leaves the book, the ID remains reserved and its queue location is cleared. This prevents ID reuse while allowing old queue nodes to be released.

A size reduction preserves priority. An increase or a price change removes the old order and matches it as a new arrival with the same ID. A partially filled maker stays at the front. Market remainders expire. See the [C++ book](../cpp/order_book.hpp) and [Python reference](../marketreplay/order_book.py).

**Scope.** The native API accepts integer and string IDs and rejects empty or ASCII-whitespace-only strings. The saved workload format uses signed 64-bit integer IDs, prices and quantities. Prices and quantities must be positive. The C++ CSV driver reads the fixed, unquoted benchmark format. It rejects fractional and out-of-range fields. C++ raises an error for a depth sum exceeding the signed 64-bit range. Python integers can exceed that range.

## Correctness gate

The [comparison runner](../marketreplay/compare.py) copies each saved trace to temporary storage. It verifies the SHA-256 digest and row counts against the benchmark summary. It then replays setup and measured events in order, with timing disabled.

For each message the runner compares the exact sequence of fills (maker, taker, price and size), any cancelled quantity, and both best quotes against Python. It also compares the final aggregate depth on both sides. Any disagreement stops the experiment before timing. The first differing output row appears in the error. Each timed pass also checks final depth. Successful verification covers these observables on the selected traces. It cannot prove equality on every possible stream.

[Native tests](../cpp/test_book.cpp) exercise queue priority, ID retirement, invalid edits and numeric bounds on both indexes. [Differential tests](../tests/test_cpp.py) use three fixed seeds with 2,000 generated events each. They include rejections and finish by sweeping both sides to expose discrepancies in resting quantities and queue order. The tests also deliberately change a fill and corrupt a saved file to check that verification fails.

## Timing protocol

- Within each round, shuffle the combinations of engine, workload and size. Time one combination at a time, on one thread. The default run has five rounds over 15 cases and three engines.
- Recompute the Python timings in this experiment. Existing timing values from the baseline CSV never enter the ratios. All three engines read the same input bytes. Parsing, process launch, compilation, trace validation and report writing occur outside the timers.
- Warm a disposable book using setup orders and up to 2,000 measured events. Start a fresh book with untimed setup for each subsequent pass. Alternate which pass comes first by round.
- Use a single timer around the loop for throughput. Use a separate pass with clock reads around each dispatch for latency. Both include local validation, matching and disposal of results. Python uses `perf_counter_ns` and C++ uses `steady_clock`. For all engines Python calculates interpolated p50, p95 and p99 with the [same percentile routine](../marketreplay/benchmark.py).
- Report the median throughput and the median of each trial percentile. The ratio divides that engine's median message rate by Python's median rate in the same case. Whiskers show the observed range. Orders/s counts only new limit and market orders in the elapsed time.
- Native code runs in a fresh subprocess per trial while Python uses the warmed parent interpreter. Allocation, runtime, compiler optimizations and dispatch differ. Timer overhead can dominate short operations. CPU frequency, process scheduling and other work on the machine can affect the results. These experiments exclude network and exchange latency. There is no cross-language memory ratio because Python's allocation tracer cannot measure native allocations on the same basis.

## Apple M3 results

On a 2024 MacBook Air M3 (ARM64), both C++ implementations agreed with Python on all 558,072 messages. The 15 traces include 555,000 timed messages and 3,072 setup messages. Larger workloads repeat the shorter prefixes.

The table reports median messages per second across five trials of 100,000 timed messages each. The [Mac console summary](../results/m3-comparison.csv) includes all three sizes and p99 latencies. The reported environment used Python 3.12.14 and Apple Clang 21.0.0.

| Workload | Python | C++ ordered map | C++ hash scan |
| --- | ---: | ---: | ---: |
| Post at 8 levels | 1,472,787 | 13,960,469 | 14,218,346 |
| Post at 256 levels | 468,689 | 11,176,410 | 1,549,269 |
| FIFO at one level | 1,098,390 | 10,975,192 | 10,655,065 |
| Sweep four levels | 927,939 | 9,654,646 | 9,853,350 |
| Mixed lifecycle | 1,240,357 | 14,396,516 | 14,219,189 |

![Throughput falls more sharply for the C++ hash scan as the number of occupied prices increases.](figures/posting.svg)

At 256 occupied prices per side, the ordered map processed **7.21 times** as many messages per second as the C++ scan and **23.85 times** as many as Python. Both posting workloads start with 512 orders and keep the same sequence of incoming IDs, sides and sizes. Spreading the orders across more prices lengthens the scan and changes queue lengths and memory locality.

At eight prices, the scan led the map by about 1.85%. Only rounded summary values are archived for this machine. Without individual trial ranges, small differences should be treated cautiously. Two price counts cannot locate a crossover.

The earlier Python-only Mac run returned 1,518,540 and 471,621 messages/s for the same two posting sizes. Those separate measurements motivated the comparison. Every ratio above uses throughput measured within the comparison itself.

## Linux Cloud results

The [archived Cloud run](../results/cloud/comparison/) includes per-trial timings and the compiler configuration. All three engines ran on the same Linux x86-64 Cloud machine with an Intel Xeon Platinum 8370C, a two-core container quota, CPython 3.12.14 and GCC 14.2.0. Five rounds over 15 input files and three engines yielded 225 trials. Each C++ variant agreed with Python on all 558,072 messages including setup and 222,000 individual fills. These counts include prefixes repeated at different sizes.

Each row reports median messages per second for 100,000 timed messages per trial, rounded to the nearest message.

| Workload | Python | C++ ordered map | C++ hash scan |
| --- | ---: | ---: | ---: |
| Post at 8 levels | 316,018 | 1,942,520 | 2,181,832 |
| Post at 256 levels | 87,423 | 1,686,697 | 539,771 |
| FIFO at one level | 267,405 | 2,947,326 | 3,310,066 |
| Sweep four levels | 228,161 | 2,980,645 | 2,532,118 |
| Mixed lifecycle | 315,825 | 4,290,318 | 4,216,953 |

**Price count changed the ranking.** At 256 levels per side, the ordered map's median rate was 3.12 times the hash scan's. The five ordered-map runs ranged from 702,198 to 2,291,834 messages/s, compared with 429,910 to 601,237 for the scan. The median per-message latency was 0.139 µs for the ordered map and 0.758 µs for the scan. Keeping prices sorted avoids searching all opposing prices on every submission.

At eight levels the scan's median rate was 1.12 times the ordered map's. The two trial ranges overlapped substantially. A small scan can be inexpensive and the workloads also differ in memory locality. Five runs on a shared machine do not establish a stable crossover point.

The two native engines isolate the price-index choice more closely than a Python-to-C++ ratio can. The Python and native implementations also differ in object representations, memory management, queue structures and language runtimes. High variance in several cases makes the recorded ranges important. The original Python-only baseline and this comparison were recorded in separate sessions.

## Output files

| File | Purpose |
| --- | --- |
| `verified.csv` | Input hashes, setup counts, timed counts, order counts and matching fill counts |
| `environment.json` | Host and runtime details, compiler, flags, timer, schedule and source digests |
| `trials.csv` | Individual timings and rates in execution order |
| `summary.csv` | Medians, throughput ranges and ratios by case |
| `report.html` | Offline comparison across sizes, rates and latencies |
