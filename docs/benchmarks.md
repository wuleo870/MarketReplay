# Python matching benchmarks

How does matching cost change when the same number of orders is distributed across more prices? The experiment compares paired synthetic streams and a separate mix of lifecycle operations. It requires Python 3.12 and the standard library. It reads no historical data.

## Reproduce a run

From the project root, run the suite on an otherwise idle machine. For comparisons, keep power settings and background activity consistent. Record thermal or battery constraints separately if relevant.

```sh
python -m marketreplay.benchmark
```

Open `data/benchmarks/report.html` to switch between stream sizes and rate definitions. Existing results are protected. For a second experiment, choose a new destination.

```sh
python -m marketreplay.benchmark --workloads post8 post256 \
  --sizes 10000 100000 --trials 7 --seed 42 --output data/posting-repeat
```

The default uses seed 42, 1,000, 10,000 and 100,000 timed messages, and five trials per case. The seed determines both the input and the order in which cases run within each round. The inputs repeat exactly for each trial. Larger runs extend the shorter stream for the same workload. Timing will vary.

## Workloads

| Name | Messages and controls |
| --- | --- |
| `post8` and `post256` | Seed 256 orders on each side, occupying 8 or 256 prices per side. Then post noncrossing limits without creating new levels. Order IDs, sides and quantities match between the two streams. |
| `fifo` and `sweep` | Four limit orders followed by one market order that fills all four. FIFO places the makers at one price. Sweep uses four prices. Both streams have the same makers, fill counts and quantities. |
| `mixed` | Each 10-message cycle submits five limits and two market orders, modifies two resting orders and cancels one. It includes a partial fill, size increase, price change and crossing limit. |

The [generator](../marketreplay/workloads.py) stops at exactly the requested count, which can cut a cycle short. For whole cycles choose multiples of ten. All IDs are integers. These are controlled exercises of the matching engine, with no claim that the message mix resembles any particular exchange.

## Measurement protocol

1. [The runner](../marketreplay/benchmark.py) shuffles the cases within each round. It precomputes each stream and warms a disposable book with setup plus the first 2,000 messages or the entire stream if shorter.
2. Throughput and latency each start from a fresh book. Their order alternates by round. A collection runs before setup, and Python's normal garbage collection remains enabled in the default environment. Generation, setup, sorting, result checks and file writes stay outside the timer.
3. Throughput uses two calls to `perf_counter_ns()` around the entire message loop. **Messages/s** includes submissions, modifications and cancellations. **Orders/s** divides new limit and market submissions by that same elapsed time. Both include dispatch, validation, matching and disposal of each returned result.
4. Latency uses two clock reads per message in a separate pass. It includes Python dispatch and clock overhead. The driver does not simulate arrival queues or network delay. Each trial computes its median, p95 and p99 using linear interpolation at zero-based rank `(n − 1) × p`. Summary columns show the median across trial estimates. The report's whiskers span minimum to maximum throughput.
5. After timing, each case gets one fresh memory pass with `tracemalloc`. It measures Python allocations from book creation through the final message, including setup. Peak records the maximum live bytes. Retained records live bytes with the final book still in scope. Previously allocated input objects, interpreter overhead and native allocations outside the tracer are excluded. A future native comparison needs a common process-memory metric.
6. All passes must produce the same final aggregated depth for a case. This check is weaker than trade-by-trade equivalence. Workload tests independently check event validity, paired order flow and trade outcomes.

## Measured Cloud baseline

One single-threaded run on a Linux 6.18.64 x86-64 Cloud instance with an Intel Xeon Platinum 8370C at a reported 2.80 GHz. CPython 3.12.14, Clang 22.1.3, garbage collection enabled, three visible logical CPUs, container CPU quota of two cores and memory cap of 8 GiB. The clock was `CLOCK_MONOTONIC`. Scheduling, CPU frequency and competing activity were uncontrolled.

The [archived Python measurements](../results/cloud/benchmarks/) include the individual trials and allocation statistics. The following rows each use 100,000 timed messages and five timing trials. Latencies are per message in microseconds. Peak allocations use MiB.

| Workload | Messages/s | New orders/s | Median | p95 | p99 | Peak |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Post 8 | 417,330 | 417,330 | 1.26 | 1.83 | 4.03 | 23.94 |
| Post 256 | 127,360 | 127,360 | 4.47 | 7.39 | 35.49 | 23.95 |
| FIFO | 353,083 | 353,083 | 1.12 | 4.59 | 7.38 | 6.00 |
| Sweep | 316,704 | 316,704 | 1.19 | 6.04 | 10.72 | 6.00 |
| Mixed | 432,443 | 302,710 | 1.61 | 2.88 | 4.70 | 2.50 |

**Price count.** The posting rate was 3.28 times as high at eight levels. The trial ranges were 391,291–438,970 and 118,783–137,577 messages/s. Finding the best opposing quote scans the price dictionary, so a wider book requires more work even when the new limit never trades. The experiment also changes queue lengths and memory locality. It cannot attribute the entire difference to scanning.

**Fills across prices.** At 100,000 messages the median market-order latency was 4.522 µs in FIFO and 5.956 µs in Sweep. The engine searches again after clearing each price. Market orders are only one fifth of this mix, so the all-message median can hide that difference. Throughput ranges overlapped, and at 1,000 messages the median throughput ordering reversed. Short runs are noisy.

**Memory.** Both complete fill cycles finish with an empty book. At 100,000 messages the traced retained memory was still about 4 MiB for each, consistent with tracking every previously accepted ID. The mixed stream accepts 70,000 new IDs in 100,000 messages. Comparing the two rates prevents mistaking an inexpensive cancellation for a newly submitted order.

These measurements are specific to the recorded Cloud environment. Language comparisons require the same host, input bytes, order semantics and timing boundaries.

## Files and reuse

| File | Contents |
| --- | --- |
| `environment.json` | UTC start time, CPU, memory, OS, Python build, clock, seed, settings and SHA-256 digests of the measured Python sources |
| `traces/*.csv` | One exact input stream per workload and size. Columns are stage, kind, ID, side, price and quantity. Empty fields are unused. Load setup rows first, then time only timed rows. |
| `trials.csv` | Raw bulk duration in nanoseconds, rates and latency quantiles per trial in execution order |
| `latency_by_action.csv` | Per-trial sample count and latency quantiles for each operation kind |
| `summary.csv` | Case medians, rate range, composition, memory and input SHA-256 |
| `report.html` | Standalone interactive results with the machine identity and trial ranges |

The [Python and C++ comparison](comparison.md) verifies the saved input hashes and checks fills, cancellations, best quotes and final depth before timing.
