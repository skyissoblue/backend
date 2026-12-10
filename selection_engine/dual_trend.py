"""Backfill the double-RPS trend pools using local Tongdaxin history."""
import argparse
from datetime import date
from os import getenv
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from .database import load_stocks
from .etf_trend import daily_metrics
from .tdx_daily import qualify
from .trend_pool import DUAL_ETF_STRATEGY, DUAL_FIELDS, DUAL_STRATEGY, WEEKLY_ETF_STRATEGY, WEEKLY_STRATEGY, read_history, save_snapshot


def backfill(folder: Path, start: date, through: date, *, weekly: bool = False, asset: str = "all") -> None:
    days = pd.date_range(start, through)
    if days.empty:
        raise ValueError("empty date range")
    stock_strategy, etf_strategy = (
        (WEEKLY_STRATEGY, WEEKLY_ETF_STRATEGY) if weekly else (DUAL_STRATEGY, DUAL_ETF_STRATEGY)
    )
    strategies = {
        "stock": (stock_strategy,), "etf": (etf_strategy,), "all": (stock_strategy, etf_strategy),
    }[asset]
    fields = [*DUAL_FIELDS, "ma60w", "ma120w", "ma200w"] if weekly else DUAL_FIELDS
    periods = (5, 10, 20, 60, 120, 200) if weekly else (5, 10, 20)
    existing = {
        strategy: {row["trade_date"] for row in read_history(strategy=strategy)["history"]}
        for strategy in strategies
    }
    universe = {}
    for stock in load_stocks():
        is_etf = stock["board"] == "ETF"
        if (etf_strategy if is_etf else stock_strategy) not in strategies:
            continue
        symbol = qualify(stock["code"])
        path = folder / f"{symbol}.parquet"
        if path.is_file():
            universe[symbol] = is_etf
    if not universe:
        raise LookupError("no cached stocks or ETFs")
    symbols = np.asarray([f"{s[2:]}.{s[:2].upper()}" for s in universe])
    etfs = np.asarray(list(universe.values()))
    with TemporaryDirectory(prefix="dual-trend-") as temp:
        metrics = np.memmap(Path(temp) / "metrics", dtype="float64", mode="w+",
                            shape=(len(universe), len(days), len(fields)))
        for i, symbol in enumerate(universe):
            close = pd.read_parquet(folder / f"{symbol}.parquet", columns=["date", "close"])
            close = close.set_index("date").close.sort_index().loc[:days[-1]].dropna()
            frame = daily_metrics(close, weekly_periods=periods)
            base = close.shift(20)
            frame["rps20"] = close.div(base.where(base > 0)).sub(1)
            frame["rps60"] = frame.rps_60
            metrics[i] = frame[fields].reindex(days).to_numpy()
        metrics.flush()
        for stop in range(len(days), 0, -16):
            first = max(0, stop - 16)
            block = np.array(metrics[:, first:stop, :])
            for i in range(stop - 1, first - 1, -1):
                day = days[i].date()
                for strategy in strategies:
                    pool = etfs if strategy == etf_strategy else ~etfs
                    if day in existing[strategy]:
                        continue
                    values = block[pool, i - first]
                    fresh = np.isfinite(values[:, 2])
                    if not fresh.any():
                        continue
                    f = pd.DataFrame(values[fresh], columns=fields)
                    f["symbol"] = symbols[pool][fresh]
                    keys = ["rps20", "rps60"]
                    f[keys] = f[keys].rank(pct=True) * 100
                    required = [key for key in fields if not weekly or key != "rps20"]
                    eligible = int(f[required].notna().all(axis=1).sum())
                    if not eligible:
                        continue
                    mask = f.rps60.gt(85) & f.ma5w.gt(f.ma10w) & f.ma10w.gt(f.ma20w)
                    if weekly:
                        mask &= f[["ma60w", "ma120w", "ma200w"]].lt(f.ma5w, axis=0).all(axis=1)
                    else:
                        mask &= f.rps20.gt(85)
                    matched = f[mask]
                    save_snapshot(day, matched, eligible, strategy=strategy)
                    print(day, "ETF" if strategy == etf_strategy else "stock", eligible, len(matched), flush=True)
        del metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--through", type=date.fromisoformat, required=True)
    parser.add_argument("--weekly", action="store_true")
    parser.add_argument("--asset", choices=("all", "stock", "etf"), default="all")
    args = parser.parse_args()
    folder = Path(getenv("TDX_DATASET_DIR", "/data/qfq-kline-data")) / "qfq"
    backfill(folder, args.start, args.through, weekly=args.weekly, asset=args.asset)


if __name__ == "__main__":
    main()
