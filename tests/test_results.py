"""Reproduce the published summaries and inputs without timing this machine."""

import csv
import json
from collections import defaultdict
from itertools import product
from pathlib import Path
from statistics import median

from marketreplay.benchmark import _save_trace
from marketreplay.compare import ENGINES
from marketreplay.workloads import WORKLOADS, make_workload

RESULTS = Path(__file__).resolve().parents[1] / "results"
BENCHMARKS = RESULTS / "cloud/benchmarks"
COMPARISON = RESULTS / "cloud/comparison"
SIZES = (1000, 10000, 100000)


def _rows(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def _key(row):
    return row["workload"], int(row["events"]), row["engine"]


def _summaries(path):
    rows = _rows(path)
    cases = {_key(row): row for row in rows}
    assert len(cases) == len(rows)
    assert cases.keys() == set(product(WORKLOADS, SIZES, ENGINES))
    return cases


def test_m3_reported_ratios():
    cases = _summaries(RESULTS / "m3-comparison.csv")
    for (name, size, _), row in cases.items():
        baseline = cases[name, size, "python"]
        ratio = int(row["events_per_second"]) / int(baseline["events_per_second"])
        assert row["rate_vs_python"] == f"{ratio:.2f}"


def test_cloud_medians_from_trials():
    cases = _summaries(COMPARISON / "summary.csv")
    count = json.loads((COMPARISON / "environment.json").read_text())["trials"]
    trials = defaultdict(list)
    for row in _rows(COMPARISON / "trials.csv"):
        rate = int(row["events"]) * 1e9 / int(row["elapsed_ns"])
        assert float(row["events_per_second"]) == rate
        trials[_key(row)].append(row)
    assert trials.keys() == cases.keys()
    fields = ("events_per_second", "orders_per_second", "p50_ns", "p95_ns", "p99_ns")
    for case, rows in trials.items():
        assert sorted(int(r["trial"]) for r in rows) == list(range(1, count + 1))
        for field in fields:
            assert float(cases[case][field]) == median(float(r[field]) for r in rows)


def test_regenerate_cloud_traces(tmp_path):
    seed = json.loads((BENCHMARKS / "environment.json").read_text())["seed"]
    digests = {}
    for name, size in product(WORKLOADS, SIZES):
        setup, events = make_workload(name, size, seed)
        digests[name, size] = _save_trace(tmp_path / "trace.csv", setup, events)
    for path in (BENCHMARKS / "summary.csv", COMPARISON / "verified.csv"):
        rows = _rows(path)
        assert len(rows) == len(digests)
        archived = {(r["workload"], int(r["events"])): r["trace_sha256"] for r in rows}
        assert archived == digests


def test_replay_and_execution_counts_reconcile():
    historical = RESULTS / "historical"
    (replay,) = _rows(historical / "replay_summary.csv")
    (liquidity,) = _rows(historical / "liquidity_summary.csv")
    comparisons = int(replay["comparisons"])
    assert comparisons == int(replay["snapshots"]) - 1
    assert comparisons == int(replay["exact_matches"]) + int(replay["mismatches"])
    assert replay["snapshots"] == liquidity["snapshots"]
    assert replay["events"] == liquidity["quote_count"]

    rows = _rows(historical / "execution_summary.csv")
    counts = {}
    for row in rows:
        key = int(row["shares"]), row["action"]
        full, paired = int(row["complete"]), int(row["paired_complete"])
        attempts = int(row["attempts"])
        assert (
            full + int(row["partial"]) == attempts == int(liquidity["usable_snapshots"])
        )
        assert 0 <= paired <= full
        counts[key] = paired
    sizes = (10, 100, 500, 1000, 5000, 10000)
    assert len(rows) == len(counts)
    assert counts.keys() == set(product(sizes, ("buy", "sell")))
    for size in sizes:
        assert counts[size, "buy"] == counts[size, "sell"]
