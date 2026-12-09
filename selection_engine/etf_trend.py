"""Compute missing ETF daily trend snapshots from cached Tongdaxin bars."""
import argparse
from datetime import date
from os import getenv
from pathlib import Path

import pandas as pd

from .database import load_stocks
from .tdx_daily import qualify
from .trend_pool import ETF_STRATEGY, FIELDS, read_history, save_snapshot

PERIODS = (60, 120, 200)
RPS = ["rps_60", "rps_120", "rps200"]


def daily_metrics(close, weekly_periods=(5, 10)):
    frame = close.rename("close").to_frame()
    weeks = close.index.to_period("W-FRI")
    weekly = close.groupby(weeks).last()
    for period, column in zip(PERIODS, RPS):
        base = close.shift(period)
        frame[column] = close.div(base.where(base > 0)).sub(1)
    for period in weekly_periods:
        prior = weekly.shift().rolling(period - 1).sum()
        frame[f"ma{period}w"] = (prior.reindex(weeks).to_numpy() + close) / period
    return frame


def backfill(folder, through=None, start=None):
    existing = {row["trade_date"] for row in read_history(strategy=ETF_STRATEGY)["history"]}
    frames = []
    for stock in load_stocks():
        if stock["board"] != "ETF":
            continue
        symbol = qualify(stock["code"])
        path = folder / f"{symbol}.parquet"
        if not path.is_file():
            continue
        close = pd.read_parquet(path, columns=["date", "close"]).set_index("date").close.sort_index().dropna()
        if through:
            close = close.loc[:pd.Timestamp(through)]
        pending = ~close.index.normalize().isin(pd.to_datetime(list(existing)))
        if start:
            pending &= close.index >= pd.Timestamp(start)
        if not pending.any():
            continue
        frame = daily_metrics(close).loc[pending].copy()
        frame["symbol"] = f"{symbol[2:]}.{symbol[:2].upper()}"
        frames.append(frame)
    if not frames:
        return
    history = pd.concat(frames)
    history[RPS] = history.groupby(level=0)[RPS].rank(pct=True) * 100
    for day, frame in history.groupby(level=0):
        eligible = int(frame[FIELDS].notna().all(axis=1).sum())
        if not eligible:
            continue
        members = frame[
            frame[RPS].gt(87).all(axis=1)
            & frame.close.gt(frame.ma5w)
            & frame.ma5w.gt(frame.ma10w)
            & frame.ma10w.gt(0)
        ]
        count = save_snapshot(day.date(), members, eligible, strategy=ETF_STRATEGY)
        print(f"{day.date()}: {count} matches, {eligible} eligible", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--through", type=date.fromisoformat)
    options = parser.parse_args()
    folder = Path(getenv("TDX_DATASET_DIR", "/data/qfq-kline-data")) / "qfq"
    backfill(folder, options.through, options.start)


if __name__ == "__main__":
    main()
