"""Calculate daily cross-sectional RPS from cached official QFQ closes."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

WINDOWS = (5, 20, 60, 120, 200)


def calculate(closes: pd.DataFrame, assets: pd.Series):
    closes = closes.sort_index()
    if closes.index.has_duplicates or closes.columns.has_duplicates:
        raise ValueError("duplicate trading dates or symbols")
    closes = closes.where(np.isfinite(closes) & closes.gt(0))
    curves, coverage = [], []
    for asset_type, symbols in assets.reindex(closes.columns).dropna().groupby(lambda s: assets[s]):
        prices = closes.loc[:, symbols.index]
        ranks = {}
        counts = {}
        for window in WINDOWS:
            returns = prices.div(prices.shift(window)).sub(1)
            ranks[f"rps_{window}"] = returns.rank(axis=1, pct=True) * 100
            counts[f"eligible_{window}"] = returns.count(axis=1)
        keys = pd.MultiIndex.from_product([prices.index, prices.columns], names=["date", "symbol"])
        result = pd.DataFrame({key: value.to_numpy().ravel() for key, value in ranks.items()}, index=keys)
        curves.append(result.loc[prices.to_numpy().ravel() > 0].reset_index().assign(asset_type=asset_type))
        coverage.append(pd.DataFrame(counts).rename_axis("date").reset_index().assign(asset_type=asset_type))
    if not curves:
        raise ValueError("no symbols with asset classification")
    return pd.concat(curves, ignore_index=True), pd.concat(coverage, ignore_index=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("cache", "universe", "output"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    args = parser.parse_args()
    frames = [pd.read_parquet(path) for path in sorted(args.cache.glob("*.parquet"))]
    if not frames:
        parser.error("no cached close batches")
    closes = pd.concat(frames, axis=1)
    closes.index = pd.to_datetime(closes.index).normalize()
    listing = pd.read_parquet(args.universe).set_index("symbol")
    assets = listing.board.eq("ETF").map({True: "etf", False: "stock"})
    curves, coverage = calculate(closes, assets)
    args.output.mkdir(parents=True, exist_ok=False)
    curves.to_parquet(args.output / "curves.parquet", index=False)
    coverage.to_csv(args.output / "coverage.csv", index=False)
    print(f"{len(curves)} rows, {curves.symbol.nunique()} symbols, "
          f"{curves.date.min().date()} through {curves.date.max().date()}")


if __name__ == "__main__":
    main()
