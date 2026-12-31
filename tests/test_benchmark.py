"""Check benchmark accounting without asserting machine-dependent speeds."""

import csv
import hashlib
import json
from statistics import median

import pytest

from marketreplay import benchmark as bench
from marketreplay.workloads import make_workload


def test_latency_interpolation_and_single_event():
    assert bench.latency_stats([10]) == {"p50_ns": 10, "p95_ns": 10, "p99_ns": 10}
    assert bench.latency_stats([110, 10, 30]) == {
        "p50_ns": 30,
        "p95_ns": 102,
        "p99_ns": pytest.approx(108.4),
    }


@pytest.mark.parametrize("trial", [1, 2])
def test_timing_excludes_setup_and_separates_the_two_clocks(monkeypatch, trial):
    setup, events = make_workload("mixed", 10, 31)
    bulk = [100, 2100]
    # Ten durations of 100 through 1000 ns, regardless of pass order.
    per_message = []
    for i in range(1, 11):
        start = 5000 + 2000 * i
        per_message.extend([start, start + 100 * i])
    clock = iter(bulk + per_message if trial == 1 else per_message + [30000, 32000])
    monkeypatch.setattr(bench, "perf_counter_ns", lambda: next(clock))
    result, groups, depth = bench._trial(setup, events, 7, trial)
    assert next(clock, None) is None
    assert result["elapsed_ns"] == 2000
    assert result["events_per_second"] == 5_000_000
    assert result["orders_per_second"] == 3_500_000
    assert result["p50_ns"] == 550
    assert result["p95_ns"] == 955
    assert result["p99_ns"] == 991
    assert {row["kind"]: row["count"] for row in groups} == {
        "limit": 5,
        "market": 2,
        "modify": 2,
        "cancel": 1,
    }
    assert depth == ([], [])


def test_setup_precedes_the_first_timer(monkeypatch):
    setup, events = make_workload("post8", 3, 42)
    calls = []
    original = bench.dispatch

    def record(book, event):
        calls.append(event)
        return original(book, event)

    def clock():
        calls.append("timer")
        return len(calls)

    monkeypatch.setattr(bench, "dispatch", record)
    monkeypatch.setattr(bench, "perf_counter_ns", clock)
    bench._timed_pass(setup, events, False)
    assert calls == setup + ["timer"] + events + ["timer"]


def _read(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def test_benchmark_artifacts_and_trial_medians(tmp_path):
    run = tmp_path / "results"
    data = bench.benchmark(
        run, sizes=[20], workloads=["post8", "mixed"], trials=2, seed=19
    )
    meta = json.loads((run / "environment.json").read_text())
    report = (run / "report.html").read_text()
    assert "__BENCHMARK__" not in report and data[0]["trace_sha256"] in report
    assert meta["seed"] == 19 and meta["trials"] == 2
    assert {"os", "architecture", "cpu", "logical_cpus", "memory_bytes"} <= meta[
        "machine"
    ].keys()
    stats = _read(run / "trials.csv")
    actions = _read(run / "latency_by_action.csv")
    assert len(stats) == 4 and len(_read(run / "summary.csv")) == 2
    for row in data:
        name = row["workload"]
        trace = run / "traces" / f"{name}-20.csv"
        assert hashlib.sha256(trace.read_bytes()).hexdigest() == row["trace_sha256"]
        events = _read(trace)
        assert sum(e["stage"] == "setup" for e in events) == row["setup_orders"]
        assert sum(e["stage"] == "timed" for e in events) == 20
        assert row["orders"] == (14 if name == "mixed" else 20)
        assert 0 <= row["retained_bytes"] <= row["peak_bytes"]
        trials = [r for r in stats if r["workload"] == name]
        assert {r["trial"] for r in trials} == {"1", "2"}
        assert sum(int(r["count"]) for r in actions if r["workload"] == name) == 40
        for key in (
            "events_per_second",
            "orders_per_second",
            "p50_ns",
            "p95_ns",
            "p99_ns",
        ):
            assert row[key] == median(float(r[key]) for r in trials)
    with pytest.raises(FileExistsError):
        bench.benchmark(run)
    assert _read(run / "trials.csv") == stats


@pytest.mark.parametrize(
    "invalid",
    [
        {"sizes": []},
        {"sizes": [0]},
        {"sizes": [10, 10]},
        {"trials": 0},
        {"workloads": ["other"]},
        {"workloads": []},
        {"workloads": ["fifo", "fifo"]},
    ],
)
def test_invalid_configuration(tmp_path, invalid):
    with pytest.raises(ValueError):
        bench.benchmark(tmp_path / "results", **invalid)
    assert not (tmp_path / "results").exists()


def test_memory_tracing_is_restored_on_error(monkeypatch):
    def fail(*args):
        raise ValueError("synthetic dispatch failure")

    monkeypatch.setattr(bench, "dispatch", fail)
    with pytest.raises(ValueError, match="dispatch failure"):
        bench._memory_pass([], [None])
    assert not bench.tracemalloc.is_tracing()


def test_macos_metadata_uses_sysctl_when_available(monkeypatch):
    from marketreplay import machine

    replies = {"machdep.cpu.brand_string": "Test processor", "hw.memsize": "1024"}
    monkeypatch.setattr(machine.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(machine.platform, "mac_ver", lambda: ("test", (), ""))
    monkeypatch.setattr(machine, "_sysctl", replies.get)
    info = machine.machine_info()
    assert info["cpu"] == "Test processor"
    assert info["memory_bytes"] == 1024
    assert info["os"] == "macOS test"
    assert "cgroup_cpu_quota_cores" not in info
