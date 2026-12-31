"""Cross-language agreement tests. Native builds are isolated in pytest's temp directory."""

import csv
import json
import os
import shutil
import subprocess
from random import Random

import pytest

from marketreplay import compare
from marketreplay.benchmark import _save_trace, benchmark
from marketreplay.order_book import OrderBook
from marketreplay.workloads import Event, dispatch, make_workload

pytestmark = pytest.mark.skipif(
    not shutil.which(os.environ.get("CXX", "c++")), reason="requires a C++17 compiler"
)


@pytest.fixture(scope="module")
def binary(tmp_path_factory):
    path = tmp_path_factory.mktemp("cpp") / "replay"
    compare.compile_cpp("replay.cpp", path)
    return path


def test_cpp_order_book(tmp_path):
    exe = tmp_path / "test_book"
    compare.compile_cpp("test_book.cpp", exe)
    subprocess.run([exe], check=True)


@pytest.mark.parametrize("seed", [42, 121, 401])
def test_random_matching_and_errors(binary, tmp_path, seed):
    rng = Random(seed)
    book = OrderBook()
    events = []
    for i in range(1, 2001):
        action = rng.choice(["limit"] * 6 + ["market", "cancel", "modify", "modify"])
        side = rng.choice(("buy", "sell"))
        price = rng.randint(97, 103)
        qty = rng.randint(1, 10)
        if action in ("modify", "cancel"):
            oid = (
                rng.choice(list(book._active))
                if book._active and rng.random() < 0.9
                else -i
            )
            if action == "modify":
                event = Event(
                    action,
                    oid,
                    None,
                    rng.choice([None, price]),
                    rng.choice([qty, None, 0]),
                )
            else:
                event = Event(action, oid, None, None, None)
        else:
            # A small fraction deliberately tries a previously used ID.
            oid = i if rng.random() < 0.95 else rng.randint(1, i)
            event = Event(action, oid, side, price if action == "limit" else None, qty)
        events.append(event)
        try:
            dispatch(book, event)
        except (KeyError, ValueError):
            pass
    # Consume every remaining maker, exposing order and size discrepancies.
    events += [
        Event("market", i, side, None, 100000)
        for i, side in [(2001, "buy"), (2002, "sell")]
    ]
    path = tmp_path / "random.csv"
    _save_trace(path, [], events)
    depth, fills = compare.verify(binary, path, [], events, allow_errors=True)
    assert depth == ["buy", "sell"] and fills > 0


def test_mismatch_stops_verification(binary, tmp_path):
    setup, events = make_workload("fifo", 5, seed=6)
    path = tmp_path / "case.csv"
    _save_trace(path, setup, events)
    # Changing a maker's quantity only becomes visible in the final fills.
    events[0] = events[0]._replace(quantity=events[0].quantity + 1)
    with pytest.raises(RuntimeError, match="differs.*output 5"):
        compare.verify(binary, path, setup, events)


def test_trace_reader_rejects_invalid_integer(binary, tmp_path):
    path = tmp_path / "broken.csv"
    path.write_text(
        "stage,kind,order_id,side,price,quantity\ntimed,limit,1,buy,10.5,2\n"
    )
    with pytest.raises(ValueError):
        compare.read_trace(path)
    with pytest.raises(RuntimeError, match="integer"):
        compare._native(binary, "verify", "cpp_map", path)


def test_compare_saved_inputs_and_refuse_corruption(binary, tmp_path, monkeypatch):
    baseline = tmp_path / "benchmarks"
    output = tmp_path / "comparison"
    benchmark(baseline, sizes=[27], workloads=["post256", "mixed"], trials=1)

    # Use the already compiled executable for this end-to-end test.
    def reuse_binary(source, target):
        shutil.copy(binary, target)
        return "test fixture"

    monkeypatch.setattr(compare, "compile_cpp", reuse_binary)
    summaries = compare.compare(baseline, output, trials=2)
    assert len(summaries) == 6
    meta = json.loads((output / "environment.json").read_text())
    assert meta["verified_events"] == 512 + 27 * 2
    assert meta["verified_fills"] > 0
    assert "__COMPARISON__" not in (output / "report.html").read_text()
    with (output / "trials.csv").open() as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 12
    assert {r["engine"] for r in rows} == set(compare.ENGINES)
    for r in summaries:
        assert r["p50_ns"] <= r["p95_ns"] <= r["p99_ns"]
        assert r["events_per_second"] >= r["orders_per_second"] > 0
        if r["engine"] == "python":
            assert r["rate_vs_python"] == 1
    with pytest.raises(FileExistsError):
        compare.compare(baseline, output)
    with (baseline / "traces/mixed-27.csv").open("a") as f:
        f.write("timed,market,300,buy,,10\n")
    with pytest.raises(ValueError, match="checksum"):
        compare.compare(baseline, tmp_path / "bad")
    assert not (tmp_path / "bad").exists()
