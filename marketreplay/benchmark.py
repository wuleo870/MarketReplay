"""Reproducible single-threaded benchmarks for the Python matching engine."""

import argparse
import csv
import gc
import hashlib
import json
import platform
import time
import tracemalloc
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from random import Random
from statistics import median, quantiles
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from .machine import machine_info
from .order_book import OrderBook
from .workloads import WORKLOADS, Event, dispatch, make_workload


def latency_stats(samples: list[int]) -> dict:
    """Linear interpolation at rank (n - 1) * p, including the endpoints."""
    if len(samples) == 1:
        return dict.fromkeys(("p50_ns", "p95_ns", "p99_ns"), samples[0])
    cuts = quantiles(samples, n=100, method="inclusive")
    return {"p50_ns": cuts[49], "p95_ns": cuts[94], "p99_ns": cuts[98]}


def _fresh(setup):
    book = OrderBook()
    for event in setup:
        dispatch(book, event)
    return book


def _state(book):
    return book.depth("buy"), book.depth("sell")


def _timed_pass(setup, events, per_event):
    # Keep event generation, setup, depth checks and sorting out of the timer.
    gc.collect()
    book = _fresh(setup)
    if per_event:
        samples = []
        for event in events:
            start = perf_counter_ns()
            dispatch(book, event)
            samples.append(perf_counter_ns() - start)
        return samples, _state(book)

    start = perf_counter_ns()
    for event in events:
        dispatch(book, event)
    elapsed = perf_counter_ns() - start
    return elapsed, _state(book)


def _memory_pass(setup, events):
    # Trace new allocations for the book, including setup. The inputs already
    # exist, and no per-event timing samples or trade history are retained.
    if tracemalloc.is_tracing():
        raise RuntimeError("Disable existing allocation tracing before benchmarking.")
    gc.collect()
    tracemalloc.start()
    try:
        book = _fresh(setup)
        for event in events:
            dispatch(book, event)
        current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return {"retained_bytes": current, "peak_bytes": peak}, _state(book)


def _trial(setup, events, orders, number):
    if tracemalloc.is_tracing():
        raise RuntimeError("Disable allocation tracing before timing.")
    # Alternate which timer runs first to reduce systematic ordering effects.
    if number % 2:
        elapsed, end = _timed_pass(setup, events, False)
        samples, check = _timed_pass(setup, events, True)
    else:
        samples, check = _timed_pass(setup, events, True)
        elapsed, end = _timed_pass(setup, events, False)
    if end != check:
        raise RuntimeError("Final depth differs between timing passes")
    if elapsed <= 0:
        raise RuntimeError(
            "Clock resolution is insufficient. Increase the event count."
        )

    groups = defaultdict(list)
    for event, ns in zip(events, samples, strict=True):
        groups[event.kind].append(ns)
    breakdown = [
        {"kind": kind, "count": len(times), **latency_stats(times)}
        for kind, times in sorted(groups.items())
    ]
    timing = {
        "elapsed_ns": elapsed,
        "events_per_second": len(events) * 1e9 / elapsed,
        "orders_per_second": orders * 1e9 / elapsed,
        **latency_stats(samples),
    }
    return timing, breakdown, end


def _save_trace(path, setup, events):
    with path.open("w", newline="", encoding="ascii") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(("stage", *Event._fields))
        for stage, stream in (("setup", setup), ("timed", events)):
            writer.writerows((stage, *event) for event in stream)
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def _metadata(sizes, workloads, trials, seed):
    clock = time.get_clock_info("perf_counter")
    files = ["order_book.py", "benchmark.py", "workloads.py", "machine.py"]
    return {
        "started_utc": datetime.now(UTC).isoformat(),
        "machine": machine_info(),
        "python": platform.python_version(),
        "implementation": platform.python_implementation(),
        "compiler": platform.python_compiler(),
        "gc_enabled": gc.isenabled(),
        "timer": clock.implementation,
        "timer_resolution_ns": clock.resolution * 1e9,
        "sizes": sizes,
        "workloads": workloads,
        "trials": trials,
        "seed": seed,
        "warmup_max_events": 2000,
        "source_sha256": {
            name: hashlib.sha256(
                Path(__file__).with_name(name).read_bytes()
            ).hexdigest()
            for name in files
        },
    }


def _measure(run, sizes, workloads, trials, seed):
    traces = run / "traces"
    traces.mkdir()
    cases = [(name, size) for name in workloads for size in sizes]
    clock_order = Random(seed)
    rows, latencies, summaries = [], [], []
    timings = defaultdict(list)
    final_depths = {}

    # Interleave cases in seeded blocks. Regenerate each stream from the same
    # seed so the largest case, rather than the whole sweep, bounds input memory.
    for number in range(1, trials + 1):
        schedule = cases.copy()
        clock_order.shuffle(schedule)
        for name, size in schedule:
            setup, events = make_workload(name, size, seed)
            orders = sum(e.kind in ("limit", "market") for e in events)
            warmup = _fresh(setup)
            for event in events[:2000]:
                dispatch(warmup, event)
            del warmup
            result, groups, state = _trial(setup, events, orders, number)
            key = name, size
            if state != final_depths.setdefault(key, state):
                raise RuntimeError(f"Inconsistent final depth across trials for {key}")
            timings[key].append(result)
            label = {"workload": name, "events": size, "trial": number}
            rows.append({**label, "orders": orders, **result})
            latencies.extend({**label, **group} for group in groups)
            del setup, events
        print(f"Timing round {number}/{trials} complete", flush=True)

    print("Measuring allocations in separate passes", flush=True)
    for name, size in cases:
        setup, events = make_workload(name, size, seed)
        counts = Counter(e.kind for e in events)
        digest = _save_trace(traces / f"{name}-{size}.csv", setup, events)
        memory, state = _memory_pass(setup, events)
        if state != final_depths[name, size]:
            raise RuntimeError(f"Final depth differs during memory pass for {name}")
        measurements = timings[name, size]
        rates = [row["events_per_second"] for row in measurements]
        summaries.append(
            {
                "workload": name,
                "events": size,
                "setup_orders": len(setup),
                "orders": counts["limit"] + counts["market"],
                "limits": counts["limit"],
                "markets": counts["market"],
                "modifies": counts["modify"],
                "cancels": counts["cancel"],
                "trials": trials,
                **{
                    key: median(row[key] for row in measurements)
                    for key in (
                        "events_per_second",
                        "orders_per_second",
                        "p50_ns",
                        "p95_ns",
                        "p99_ns",
                    )
                },
                "min_events_per_second": min(rates),
                "max_events_per_second": max(rates),
                **memory,
                "trace_sha256": digest,
            }
        )
        del setup, events
    _write_csv(run / "trials.csv", rows)
    _write_csv(run / "latency_by_action.csv", latencies)
    _write_csv(run / "summary.csv", summaries)
    return summaries


def benchmark(
    output: Path, *, sizes=(1000, 10000, 100000), workloads=WORKLOADS, trials=5, seed=42
):
    if output.exists():
        raise FileExistsError(f"{output} exists. Choose a new --output directory.")
    if type(trials) is not int or trials < 1 or type(seed) is not int:
        raise ValueError("Use a positive trial count and an integer seed.")
    if (
        not sizes
        or len(set(sizes)) != len(sizes)
        or any(type(size) is not int or size < 1 for size in sizes)
    ):
        raise ValueError("Use distinct positive event counts.")
    if (
        not workloads
        or len(set(workloads)) != len(workloads)
        or any(name not in WORKLOADS for name in workloads)
    ):
        raise ValueError("Choose distinct known workloads.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        run = Path(temp) / "run"
        run.mkdir()
        meta = _metadata(sizes, workloads, trials, seed)
        summaries = _measure(run, sizes, workloads, trials, seed)
        (run / "environment.json").write_text(json.dumps(meta, indent=2) + "\n")
        template = (
            Path(__file__)
            .with_name("benchmark_report.html")
            .read_text(encoding="utf-8")
        )
        data = json.dumps({"environment": meta, "results": summaries}, allow_nan=False)
        page = template.replace("__BENCHMARK__", data.replace("<", "\\u003c"))
        (run / "report.html").write_text(page, encoding="utf-8")
        run.rename(output)
    return summaries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("data/benchmarks"))
    parser.add_argument("--sizes", nargs="+", type=int, default=[1000, 10000, 100000])
    parser.add_argument("--workloads", nargs="+", choices=WORKLOADS, default=WORKLOADS)
    parser.add_argument("--trials", type=int, default=5)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    try:
        results = benchmark(**vars(args))
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Benchmark failed. {error}\n")
    print(
        "Workload    Events     Events/s     Orders/s    p50 µs    p95 µs    p99 µs   Peak MiB"
    )
    for r in results:
        print(
            f"{r['workload']:<9} {r['events']:>8,} {r['events_per_second']:>12,.0f}"
            f" {r['orders_per_second']:>12,.0f} {r['p50_ns'] / 1000:>9.2f}"
            f" {r['p95_ns'] / 1000:>9.2f} {r['p99_ns'] / 1000:>9.2f}"
            f" {r['peak_bytes'] / 2**20:>10.2f}"
        )
    print(f"Open {(args.output / 'report.html').resolve()}")


if __name__ == "__main__":
    main()
