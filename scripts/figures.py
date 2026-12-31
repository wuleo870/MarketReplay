"""Draw the two published figures from their archived CSVs. No plotting dependencies."""

import argparse
import csv
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INK, MUTED, LINE = "#122938", "#48616d", "#dce5e7"
TEAL, ORANGE, BLUE = "#02786f", "#c5582a", "#426799"


def read_rows(file):
    with (ROOT / "results" / file).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def paired_bars(title, subtitle, labels, panels, note):
    """Two panels share a zero baseline, scale and row order."""
    bottom = 134 + 46 * len(labels)
    height = bottom + 79
    out = [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="940" height="{height}" '
            f'viewBox="0 0 940 {height}" role="img" aria-labelledby="title desc">'
        ),
        f'<title id="title">{escape(title)}</title>',
        f'<desc id="desc">{escape(subtitle)}. {escape(note)}</desc>',
        '<rect width="100%" height="100%" fill="#f6f9fa"/>',
        '<g font-family="Arial, Helvetica, sans-serif" font-size="16">',
    ]

    def text(x, y, label, size=16, weight=400, color=INK, align="start"):
        out.append(
            f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" '
            f'fill="{color}" text-anchor="{align}">{escape(str(label))}</text>'
        )

    text(26, 40, title, 26, 700)
    text(26, 68, subtitle, 17, color=MUTED)
    for i, (label, _) in enumerate(labels):
        text(26, 158 + 46 * i, label, 17, 700)

    for x, (heading, values) in zip((204, 580), panels, strict=True):
        text(x, 113, heading, 18, 700)
        for tick in (0, 5, 10, 15):
            pos = x + 18 * tick
            out.append(f'<path d="M{pos} 129V{bottom}" stroke="{LINE}"/>')
            text(pos, bottom + 20, tick, 14, color=MUTED, align="middle")
        for i, ((_, color), value) in enumerate(zip(labels, values, strict=True)):
            if not 0 <= value <= 15:
                raise ValueError("The shared axis covers 0 to 15")
            y = 140 + 46 * i
            out.append(
                f'<rect x="{x}" y="{y}" width="{value * 18:.2f}" height="24" '
                f'rx="2" fill="{color}"/>'
            )
            text(x + 334, y + 18, f"{value:.2f}", 18, 700, align="end")

    out.append(f'<path d="M26 {bottom + 36}H914" stroke="{LINE}"/>')
    text(26, bottom + 62, note, 16, color=MUTED)
    return "\n".join([*out, "</g>", "</svg>", ""])


def posting():
    rates = {
        (row["workload"], row["engine"]): int(row["events_per_second"])
        for row in read_rows("m3-comparison.csv")
        if int(row["events"]) == 100_000
    }
    engines = ("cpp_map", "cpp_scan", "python")
    panels = [
        (f"{n} prices per side", [rates[f"post{n}", e] / 1e6 for e in engines])
        for n in (8, 256)
    ]
    ratio = rates["post256", "cpp_map"] / rates["post256", "cpp_scan"]
    return paired_bars(
        "Posting throughput by price index",
        "Million messages per second  ·  Apple M3  ·  100,000 limits per trial  ·  Median of five trials",
        [("C++ ordered map", TEAL), ("C++ hash scan", ORANGE), ("Python", BLUE)],
        panels,
        f"Both books start with 512 orders. At 256 prices per side, map throughput was {ratio:.2f}× that of the hash scan.",
    )


def slippage():
    rows = {
        r["action"]: r
        for r in read_rows("historical/execution_summary.csv")
        if int(r["shares"]) == 10_000
    }
    panels = [
        (label, [float(rows[side][key]) for side in ("buy", "sell")])
        for label, key in [
            ("Completed orders by side", "mean_cents"),
            ("Same snapshots for both sides", "paired_mean_cents"),
        ]
    ]
    buys, sells = (int(rows[side]["complete"]) for side in ("buy", "sell"))
    pairs = int(rows["buy"]["paired_complete"])
    return paired_bars(
        "How snapshot selection changes slippage",
        "Mean cents per share beyond the best quote  ·  Simulated 10,000-share orders  ·  One Polymarket token",
        [("Buy", BLUE), ("Sell", TEAL)],
        panels,
        f"The first comparison uses {buys:,} buys and {sells:,} sells. The second uses the same {pairs:,} snapshots for both sides.",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="Fail on stale or missing figures"
    )
    args = parser.parse_args()
    for name, chart in (("posting", posting), ("slippage", slippage)):
        path = ROOT / "docs" / "figures" / f"{name}.svg"
        svg = chart()
        if args.check:
            if not path.exists() or path.read_text(encoding="utf-8") != svg:
                raise SystemExit(f"Run python scripts/figures.py to update {path.name}")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(svg, encoding="utf-8")
        print("Verified" if args.check else "Wrote", path.relative_to(ROOT))


if __name__ == "__main__":
    main()
