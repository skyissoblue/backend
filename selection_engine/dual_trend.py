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
from .trend_pool import DUAL_ETF_STRATEGY, DUAL_FIELDS, DUAL_STRATEGY, read_history, save_snapshot


def backfill(folder: Path, start: date, through: date) -> None:
    days = pd.date_range(start, through)
    if days.empty:
        raise ValueError("empty date range")
    existing = {
        strategy: {row["trade_date"] for row in read_history(strategy=strategy)["history"]}
        for strategy in (DUAL_STRATEGY, DUAL_ETF_STRATEGY)
    }
    universe = {}
    for stock in load_stocks():
        symbol = qualify(stock["code"])
        path = folder / f"{symbol}.parquet"
        if path.is_file():
            universe[symbol] = stock["board"] == "ETF"
    if not universe:
        raise LookupError("no cached stocks or ETFs")
    symbols = np.asarray([f"{s[2:]}.{s[:2].upper()}" for s in universe])
    etfs = np.asarray(list(universe.values()))
    with TemporaryDirectory(prefix="dual-trend-") as temp:
        metrics = np.memmap(Path(temp) / "metrics", dtype="float64", mode="w+",
                            shape=(len(universe), len(days), len(DUAL_FIELDS)))
        for i, symbol in enumerate(universe):
            close = pd.read_parquet(folder / f"{symbol}.parquet", columns=["date", "close"])
            close = close.set_index("date").close.sort_index().loc[:days[-1]].dropna()
            frame = daily_metrics(close, weekly_periods=(5, 10, 20))
            base = close.shift(20)
            frame["rps20"] = close.div(base.where(base > 0)).sub(1)
            frame["rps60"] = frame.rps_60
            metrics[i] = frame[DUAL_FIELDS].reindex(days).to_numpy()
        metrics.flush()
        for stop in range(len(days), 0, -16):
            first = max(0, stop - 16)
            block = np.array(metrics[:, first:stop, :])
            for i in range(stop - 1, first - 1, -1):
                day = days[i].date()
                for strategy, pool in ((DUAL_STRATEGY, ~etfs), (DUAL_ETF_STRATEGY, etfs)):
                    if day in existing[strategy]:
                        continue
                    values = block[pool, i - first]
                    fresh = np.isfinite(values[:, 2])
                    if not fresh.any():
                        continue
                    f = pd.DataFrame(values[fresh], columns=DUAL_FIELDS)
                    f["symbol"] = symbols[pool][fresh]
                    keys = ["rps20", "rps60"]
                    f[keys] = f[keys].rank(pct=True) * 100
                    eligible = int(f[DUAL_FIELDS].notna().all(axis=1).sum())
                    if not eligible:
                        continue
                    matched = f[f[keys].gt(85).all(axis=1) & f.ma5w.gt(f.ma10w) & f.ma10w.gt(f.ma20w)]
                    save_snapshot(day, matched, eligible, strategy=strategy)
                    print(day, "ETF" if strategy == DUAL_ETF_STRATEGY else "stock", eligible, len(matched), flush=True)
        del metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--through", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    folder = Path(getenv("TDX_DATASET_DIR", "/data/qfq-kline-data")) / "qfq"
    backfill(folder, args.start, args.through)


if __name__ == "__main__":
    main()
