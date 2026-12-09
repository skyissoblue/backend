"""Historical ETF trend screening from cached Tongdaxin adjusted daily bars."""
from functools import lru_cache
from pathlib import Path

import pandas as pd

from .database import load_stocks
from .tdx_daily import qualify


@lru_cache(maxsize=1)
def _prices(folder: Path, revision: tuple):
    series = {}
    names = {}
    for stock in load_stocks():
        if stock["board"] != "ETF":
            continue
        symbol = qualify(stock["code"])
        path = folder / f"{symbol}.parquet"
        if path.is_file():
            bars = pd.read_parquet(path, columns=["date", "close"])
            series[symbol] = bars.set_index("date").close.sort_index()
            names[symbol] = stock["name"]
    days = sorted({day for prices in series.values() for day in prices.index})
    return series, names, days


def screen(folder: Path, requested_day=None):
    revision = tuple(sorted((p.name, p.stat().st_mtime_ns) for p in folder.glob("*.parquet")))
    series, names, days = _prices(folder, revision)
    if not days:
        return {"date": None, "dates": [], "eligible_count": 0, "members": []}
    day = pd.Timestamp(requested_day) if requested_day else days[-1]
    if day not in days:
        raise LookupError("ETF trading date not available")
    rows = []
    for symbol, prices in series.items():
        if day not in prices.index:
            continue
        history = prices.loc[:day].dropna()
        if history.empty or history.index[-1] != day:
            continue
        close = history.iloc[-1]
        weekly = history.resample("W-FRI").last().dropna()
        row = {
            "symbol": f"{symbol[2:]}.{symbol[:2].upper()}",
            "name": names[symbol],
            "close_price": close,
            "ma5w": weekly.iloc[-5:].mean() if len(weekly) >= 5 else float("nan"),
            "ma10w": weekly.iloc[-10:].mean() if len(weekly) >= 10 else float("nan"),
        }
        for period in (60, 120, 200):
            base = history.iloc[-1 - period] if len(history) > period else None
            row[f"rps{period}"] = close / base - 1 if base is not None and base > 0 else None
        rows.append(row)
    frame = pd.DataFrame(rows)
    keys = ["rps60", "rps120", "rps200"]
    members = []
    eligible = 0
    if not frame.empty:
        frame[keys] = frame[keys].rank(pct=True) * 100
        eligible = int(frame[keys + ["ma5w", "ma10w"]].notna().all(axis=1).sum())
        selected = frame[
            frame[keys].gt(87).all(axis=1)
            & frame.close_price.gt(frame.ma5w)
            & frame.ma5w.gt(frame.ma10w)
        ].sort_values(["rps200", "rps60", "symbol"], ascending=[False, False, True])
        members = selected.to_dict("records")
    return {
        "date": day.date().isoformat(),
        "dates": [value.date().isoformat() for value in days],
        "eligible_count": eligible,
        "members": members,
    }
