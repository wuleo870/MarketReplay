"""Check Python/C++ agreement on Phase 5 traces before timing any engine."""

import argparse
import csv
import hashlib
import json
import os
import shutil
import subprocess
from itertools import chain, zip_longest
from pathlib import Path
from random import Random
from statistics import median
from tempfile import TemporaryDirectory

from .benchmark import _fresh, _metadata, _trial, _write_csv, latency_stats
from .order_book import OrderBook
from .workloads import WORKLOADS, Event, dispatch

CPP = Path(__file__).resolve().parents[1] / "cpp"
ENGINES = ("python", "cpp_map", "cpp_scan")
FLAGS = ("-std=c++17", "-O3", "-Wall", "-Wextra", "-pedantic")


def compile_cpp(source: str, binary: Path) -> str:
    compiler = shutil.which(os.environ.get("CXX", "c++"))
    if not compiler:
        raise FileNotFoundError("Install a C++17 compiler or set CXX to its path.")
    subprocess.run([compiler, *FLAGS, CPP / source, "-o", binary], check=True)
    return subprocess.check_output([compiler, "--version"], text=True).splitlines()[0]


def read_trace(path: Path):
    """Read the integer-ID format emitted by benchmark._save_trace."""
    setup, events = [], []
    with path.open(newline="", encoding="ascii") as stream:
        reader = csv.reader(stream)
        if next(reader, []) != ["stage", *Event._fields]:
            raise ValueError(f"Unexpected trace header in {path.name}")
        for stage, kind, oid, side, price, quantity in reader:
            if stage not in ("setup", "timed") or (stage == "setup" and events):
                raise ValueError(f"Invalid stage at line {reader.line_num}")
            event = Event(
                kind,
                int(oid),
                side or None,
                int(price) if price else None,
                int(quantity) if quantity else None,
            )
            (setup if stage == "setup" else events).append(event)
    return setup, events


def _depth_lines(depth):
    return [
        side + "".join(f" {p}:{q}" for p, q in levels)
        for side, levels in zip(("buy", "sell"), depth, strict=True)
    ]


def _native(binary, mode, engine, path):
    proc = subprocess.run(
        [binary, mode, engine, path], text=True, capture_output=True, check=False
    )
    if proc.returncode:
        raise RuntimeError(
            f"{engine} failed on {path.name} ({proc.returncode}): {proc.stderr.strip()}"
        )
    return proc.stdout.splitlines()


def verify(binary, path, setup, events, *, allow_errors=False):
    """Compare ordered fills, cancellation quantities, BBO and terminal depth."""
    book = OrderBook()
    expected = []
    fills = 0
    for event in chain(setup, events):
        try:
            result = dispatch(book, event)
            if isinstance(result, int):
                outcome = f"cancel {result}"
            else:
                fills += len(result)
                outcome = "fills" + "".join(
                    f" {t.maker_id}:{t.taker_id}:{t.price}:{t.quantity}" for t in result
                )
        except (KeyError, ValueError) as exc:
            if not allow_errors:
                raise
            outcome = "inactive" if isinstance(exc, KeyError) else "invalid"
        expected.append(f"{outcome} | {book.best_bid or 0} {book.best_ask or 0}")
    depth = _depth_lines((book.depth("buy"), book.depth("sell")))
    expected.extend(depth)
    for engine in ENGINES[1:]:
        actual = _native(binary, "verify", engine, path)
        for i, (ref, got) in enumerate(zip_longest(expected, actual), start=1):
            if ref != got:
                raise RuntimeError(
                    f"{engine} differs on {path.name} output {i}: Python {ref!r}, C++ {got!r}"
                )
    return depth, fills


def _preflight(baseline, work, binary):
    """Snapshot and hash inputs to prevent them changing between checks and runs."""
    with (baseline / "summary.csv").open(newline="") as f:
        rows = list(csv.DictReader(f))
    cases = {}
    checks = []
    for row in rows:
        name, size = row["workload"], int(row["events"])
        if name not in WORKLOADS or size < 1 or (name, size) in cases:
            raise ValueError(f"Invalid or duplicate case {name} {size}")
        path = work / f"{name}-{size}.csv"
        shutil.copyfile(baseline / "traces" / path.name, path)
        with path.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        if digest != row["trace_sha256"]:
            raise ValueError(f"Trace checksum mismatch for {path.name}")
        setup, events = read_trace(path)
        orders = sum(e.kind in ("limit", "market") for e in events)
        if (len(setup), len(events), orders) != (
            int(row["setup_orders"]),
            size,
            int(row["orders"]),
        ):
            raise ValueError(f"Trace counts disagree with summary for {path.name}")
        depth, fills = verify(binary, path, setup, events)
        cases[name, size] = (path, orders, depth)
        checks.append(
            {
                "workload": name,
                "events": size,
                "setup_events": len(setup),
                "orders": orders,
                "fills": fills,
                "trace_sha256": digest,
            }
        )
    if not cases:
        raise ValueError("No benchmark traces to compare")
    return cases, checks


def _time_case(binary, engine, case, size, number):
    path, orders, expected = case
    if engine == "python":
        setup, events = read_trace(path)
        warmup = _fresh(setup)
        for event in events[:2000]:
            dispatch(warmup, event)
        del warmup
        metrics, _, depth = _trial(setup, events, orders, number)
        if _depth_lines(depth) != expected:
            raise RuntimeError(f"Python final depth changed for {path.name}")
        return metrics

    mode = "bulk-first" if number % 2 else "latency-first"
    lines = _native(binary, mode, engine, path)
    if len(lines) != 6 or lines[:4] != expected * 2:
        raise RuntimeError(f"{engine} final depth changed for {path.name}")
    elapsed = int(lines[4])
    samples = list(map(int, lines[5].split()))
    if len(samples) != size or elapsed <= 0 or min(samples) < 0:
        raise RuntimeError(f"Invalid timing data from {engine} on {path.name}")
    return {
        "elapsed_ns": elapsed,
        "events_per_second": size * 1e9 / elapsed,
        "orders_per_second": orders * 1e9 / elapsed,
        **latency_stats(samples),
    }


def _measure(binary, cases, trials, seed):
    rng = Random(seed)
    records = []
    schedule = [(name, size, engine) for name, size in cases for engine in ENGINES]
    for number in range(1, trials + 1):
        rng.shuffle(schedule)
        for name, size, engine in schedule:
            values = _time_case(binary, engine, cases[name, size], size, number)
            records.append(
                {
                    "workload": name,
                    "events": size,
                    "engine": engine,
                    "trial": number,
                    **values,
                }
            )
        print(f"Timing round {number}/{trials} complete", flush=True)

    summaries = []
    for name, size in cases:
        reference = median(
            r["events_per_second"]
            for r in records
            if (r["workload"], r["events"], r["engine"]) == (name, size, "python")
        )
        for engine in ENGINES:
            rows = [
                r
                for r in records
                if (r["workload"], r["events"], r["engine"]) == (name, size, engine)
            ]
            rates = [r["events_per_second"] for r in rows]
            medians = {
                k: median(r[k] for r in rows)
                for k in (
                    "events_per_second",
                    "orders_per_second",
                    "p50_ns",
                    "p95_ns",
                    "p99_ns",
                )
            }
            summaries.append(
                {
                    "workload": name,
                    "events": size,
                    "engine": engine,
                    **medians,
                    "min_events_per_second": min(rates),
                    "max_events_per_second": max(rates),
                    "rate_vs_python": medians["events_per_second"] / reference,
                }
            )
    return records, summaries


def compare(baseline: Path, output: Path, trials=5, seed=42):
    if type(trials) is not int or trials < 1:
        raise ValueError("Use a positive number of timing trials")
    if output.exists():
        raise FileExistsError(f"{output} exists. Choose a new --output directory.")
    if not (baseline / "summary.csv").is_file():
        raise FileNotFoundError(
            "Run python -m marketreplay.benchmark first or specify --baseline."
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp).resolve()
        binary = work / "replay"
        print("Building the C++17 replay driver", flush=True)
        compiler = compile_cpp("replay.cpp", binary)
        print("Checking trace hashes and comparing each event with Python", flush=True)
        cases, checks = _preflight(baseline, work, binary)
        verified = sum(r["events"] + r["setup_events"] for r in checks)
        print(f"Both C++ engines matched Python on {verified:,} messages", flush=True)
        meta = _metadata(
            sorted({k[1] for k in cases}), sorted({k[0] for k in cases}), trials, seed
        )
        meta.update(
            compiler_cpp=compiler,
            flags=" ".join(FLAGS),
            verified_events=verified,
            native_timer="std::chrono::steady_clock",
            verified_fills=sum(r["fills"] for r in checks),
        )
        for path in [Path(__file__), CPP / "order_book.hpp", CPP / "replay.cpp"]:
            meta["source_sha256"][path.name] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
        records, summaries = _measure(binary, cases, trials, seed)
        run = work / "run"
        run.mkdir()
        _write_csv(run / "verified.csv", checks)
        _write_csv(run / "trials.csv", records)
        _write_csv(run / "summary.csv", summaries)
        (run / "environment.json").write_text(json.dumps(meta, indent=2) + "\n")
        template = (
            Path(__file__)
            .with_name("comparison_report.html")
            .read_text(encoding="utf-8")
        )
        payload = json.dumps(
            {"environment": meta, "results": summaries}, allow_nan=False
        )
        page = template.replace("__COMPARISON__", payload.replace("<", "\\u003c"))
        (run / "report.html").write_text(page, encoding="utf-8")
        run.rename(output.resolve())
    return summaries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, default=Path("data/benchmarks"))
    parser.add_argument("--output", type=Path, default=Path("data/comparison"))
    parser.add_argument("--trials", type=int, default=5)
    parser.add_argument("--seed", type=int, default=42, help="timing schedule seed")
    args = parser.parse_args()
    try:
        summaries = compare(**vars(args))
    except (
        OSError,
        ValueError,
        KeyError,
        RuntimeError,
        subprocess.CalledProcessError,
    ) as exc:
        parser.exit(1, f"Comparison failed. {exc}\n")
    print("Workload   Messages   Engine      Messages/s   vs Python    p99 µs")
    for row in summaries:
        print(
            f"{row['workload']:<9} {row['events']:>9,}   {row['engine']:<9}"
            f" {row['events_per_second']:>12,.0f} {row['rate_vs_python']:>10.2f}×"
            f" {row['p99_ns'] / 1000:>9.3f}"
        )
    print(f"Open {(args.output / 'report.html').resolve()}")


if __name__ == "__main__":
    main()
