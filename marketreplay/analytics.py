"""Study displayed liquidity and hypothetical market orders offline."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb

DEFAULT_SIZES = (10, 100, 500, 1000, 5000, 10000)


def _rows(db, query):
    result = db.execute(query)
    fields = [column[0] for column in result.description]
    return [dict(zip(fields, row, strict=True)) for row in result.fetchall()]


def calculate(db, sizes=DEFAULT_SIZES):
    """Materialize session-local analytics, leaving the original replay intact."""
    if not sizes or any(type(s) is not int or not 1 <= s <= 10**9 for s in sizes):
        raise ValueError("Use whole share sizes between 1 and 1,000,000,000.")
    if len(set(sizes)) != len(sizes):
        raise ValueError("Order sizes must be distinct.")
    metadata = _rows(db, "SELECT * FROM dataset")
    if len(metadata) != 1 or metadata[0]["units_per_one"] != 1_000_000:
        raise ValueError("Expected one MarketReplay token in millionths.")
    db.execute(Path(__file__).with_name("liquidity.sql").read_text())
    summary = _rows(db, "SELECT * FROM liquidity_summary")[0]
    if not summary["usable_snapshots"]:
        raise ValueError("No snapshots with a positive spread and both sides quoted.")
    db.execute("SET VARIABLE sizes = ?", [sorted(sizes)])
    db.execute(Path(__file__).with_name("execution.sql").read_text())
    return {
        "dataset": metadata[0],
        "summary": summary,
        "executions": _rows(
            db, "SELECT * FROM execution_summary ORDER BY shares, action"
        ),
        "timeline": _rows(db, "SELECT * FROM time_buckets ORDER BY bin"),
    }


def analyze(database: Path, output: Path, sizes=DEFAULT_SIZES) -> dict:
    """Export reproducible tables and a standalone, network-free report."""
    if output.exists():
        raise FileExistsError(f"{output} already exists. Choose another --output.")
    if not database.is_file():
        raise FileNotFoundError(
            f"Missing {database}. Run python -m marketreplay.history sample first."
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        run = Path(temp) / "run"
        run.mkdir()
        with duckdb.connect(str(database), read_only=True) as db:
            data = calculate(db, sizes)
            for table in (
                "dataset",
                "liquidity_summary",
                "execution_summary",
                "time_buckets",
            ):
                db.table(table).write_csv(str(run / f"{table}.csv"), header=True)
            for table in ("quote_metrics", "snapshot_metrics", "simulated_executions"):
                db.table(table).write_parquet(
                    str(run / f"{table}.parquet"), compression="zstd"
                )

        template = Path(__file__).with_name("report.html").read_text(encoding="utf-8")
        # Source labels may be supplied by the user. Keep them inside the JSON block.
        payload = json.dumps(data, allow_nan=False, separators=(",", ":")).replace(
            "<", "\\u003c"
        )
        (run / "report.html").write_text(
            template.replace("__REPORT_DATA__", payload), encoding="utf-8"
        )
        run.rename(output)
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "database", type=Path, nargs="?", default=Path("data/sample/market.duckdb")
    )
    parser.add_argument("--output", type=Path, default=Path("data/analytics"))
    parser.add_argument(
        "--sizes", type=int, nargs="+", default=DEFAULT_SIZES, metavar="SHARES"
    )
    args = parser.parse_args()
    try:
        results = analyze(args.database, args.output, args.sizes)
    except (OSError, ValueError, duckdb.Error) as error:
        parser.exit(1, f"Analysis failed. {error}\n")
    summary = results["summary"]
    print(
        f"{summary['usable_snapshots']:,} of {summary['snapshots']:,} snapshots eligible"
    )
    attempts = sum(row["attempts"] for row in results["executions"])
    print(f"{attempts:,} hypothetical orders with liquidity reset for each scenario")
    print(f"Open {(args.output / 'report.html').resolve()}")


if __name__ == "__main__":
    main()
