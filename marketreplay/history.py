"""Normalize and replay one outcome token from a Polymarket L2 capture."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb

from . import sample
from .replay import replay


def normalize(
    db, books: Path, changes: Path, asset: str, origin: str, source: str
) -> None:
    """Build event and level tables in a fresh DuckDB database."""
    if origin not in {"historical", "synthetic", "unverified"}:
        raise ValueError("unknown data origin")
    db.read_parquet(str(books)).create_view("raw_books")
    db.read_parquet(str(changes)).create_view("raw_changes")
    db.execute("SET VARIABLE token = ?", [asset])
    db.execute(Path(__file__).with_name("normalize.sql").read_text())
    db.execute(
        """CREATE TABLE dataset AS
           SELECT ? AS origin, ? AS asset_id, market, 1000000 AS units_per_one,
                  ? AS source
           FROM stream LIMIT 1""",
        [origin, asset, source],
    )
    db.execute("DROP TABLE stream")
    db.execute("DROP VIEW raw_books")
    db.execute("DROP VIEW raw_changes")


def _check_output(output: Path) -> None:
    if output.exists():
        raise FileExistsError(f"{output} already exists. Choose another --output.")


def build(
    books: Path,
    changes: Path,
    asset: str,
    output: Path,
    *,
    origin: str = "unverified",
    source: str = "Local input",
) -> dict:
    """Publish a complete run only after normalization, replay and export succeed."""
    _check_output(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        run = Path(tmp) / "run"
        run.mkdir()
        with duckdb.connect(str(run / "market.duckdb"), config={"threads": 2}) as db:
            normalize(db, books, changes, asset, origin, source)
            replay(db, run)
            db.execute(Path(__file__).with_name("summary.sql").read_text())
            db.execute("CHECKPOINT")
            tables = (
                "dataset",
                "events",
                "levels",
                "quotes",
                "comparisons",
                "differences",
            )
            for table in tables:
                db.table(table).write_parquet(
                    str(run / f"{table}.parquet"), compression="zstd"
                )
            db.execute("SELECT * FROM summary")
            columns = [field[0] for field in db.description]
            summary = dict(zip(columns, db.fetchone(), strict=True))
        run.rename(output)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("sample", help="fetch and verify the CC BY 4.0 sample")
    demo.add_argument("--cache", type=Path, default=Path("data/raw"))
    demo.add_argument("--asset", default=sample.ASSET)
    demo.add_argument("--output", type=Path, default=Path("data/sample"))
    local = commands.add_parser(
        "local", help="replay a compatible pair of Parquet files"
    )
    local.add_argument("books", type=Path)
    local.add_argument("changes", type=Path)
    local.add_argument("--asset", required=True)
    local.add_argument("--output", type=Path, required=True)
    local.add_argument(
        "--origin",
        choices=["historical", "synthetic", "unverified"],
        default="unverified",
    )
    args = parser.parse_args()
    try:
        _check_output(args.output)
        if args.command == "sample":
            source = (
                f"{sample.CREDIT}, {sample.SOURCE}/tree/{sample.REVISION}/sample, "
                "CC BY 4.0 https://creativecommons.org/licenses/by/4.0/ "
                "Filtered, normalized and replayed by MarketReplay."
            )
            books = sample.sample_file(args.cache, "books")
            changes = sample.sample_file(args.cache, "price_changes")
            origin = "historical"
        else:
            books, changes, origin = args.books, args.changes, args.origin
            source = f"Local files {books.name} and {changes.name}"
        summary = build(
            books, changes, args.asset, args.output, origin=origin, source=source
        )
    except (ValueError, OSError, duckdb.Error) as error:
        parser.exit(1, f"Replay failed. {error}\n")
    for key, value in summary.items():
        print(f"{key:>20}  {value if value is not None else 'n/a'}")
    print(f"Saved to {args.output}")


if __name__ == "__main__":
    main()
