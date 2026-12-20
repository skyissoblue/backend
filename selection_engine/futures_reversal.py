"""Screen settled futures bars for MACD divergence confirmed by a cross."""
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

import pandas as pd


PERIODS = {"30m": "30m", "60m": "1h", "120m": "1h", "1d": "1d", "1w": "1d"}


def two_hour_bars(bars, calendar):
    # Night observations belong to the next trading day, including weekends.
    dates = bars.index.normalize() + pd.to_timedelta((bars.index.hour >= 18).astype(int), unit="D")
    positions = calendar.searchsorted(dates)
    bars = bars.loc[positions < len(calendar)].copy()
    bars["day"] = calendar[positions[positions < len(calendar)]]
    if not bars.empty:
        bars = bars[bars.day != bars.day.iloc[0]].copy()
    groups = bars.groupby("day", sort=False)
    bars["pair"] = groups.cumcount() // 2
    bars["timestamp"] = bars.index
    merged = bars.groupby(["day", "pair"], sort=False).agg(
        Open=("Open", "first"), Volume=("Volume", "sum"),
        Close=("Close", "last"), High=("High", "max"), Low=("Low", "min"),
        timestamp=("timestamp", "last"), count=("Close", "size"),
    )
    complete = merged["count"].eq(2) | merged.timestamp.dt.strftime("%H:%M").eq("15:00")
    return merged.loc[complete].set_index("timestamp")[["Open", "High", "Low", "Close", "Volume"]]


def dif_divergence(prices, dif, *, bullish):
    """Compare a fresh extreme with the latest confirmed two-bar swing."""
    current = len(prices) - 1
    sign = 1 if bullish else -1
    extremes = prices * sign
    for previous in range(current - 3, 1, -1):
        price = extremes.iloc[previous]
        neighbors = extremes.iloc[previous - 2:previous + 3].drop(extremes.index[previous])
        if not (price < neighbors).all():
            continue
        latest_price = extremes.iloc[current]
        if latest_price >= price or latest_price > extremes.iloc[previous + 1:current].min():
            return None
        if sign * dif.iloc[current] <= sign * dif.iloc[previous]:
            return None
        return dict(
            previous_cross=prices.index[previous].isoformat(),
            cross=prices.index[current].isoformat(), previous_price=float(prices.iloc[previous]),
            price=float(prices.iloc[current]), previous_dif=float(dif.iloc[previous]),
            dif=float(dif.iloc[current]),
        )
    return None


def macd_dif(close):
    return close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()


def macd_above_signal(dif):
    spread = dif - dif.ewm(span=9, adjust=False).mean()
    return spread.where(spread.ne(0)).ffill().gt(0)


def dif_bottom_since_golden_cross(lows, dif):
    direction = macd_above_signal(dif)
    golden = direction & ~direction.shift(fill_value=False)
    earlier = golden.iloc[1:-1]
    if not earlier.any():
        return None
    previous = earlier[earlier].index[-1]
    current = lows.index[-1]
    prior_low = lows.loc[previous:current].iloc[:-1].min()
    if lows.loc[current] >= prior_low or dif.loc[current] <= dif.loc[previous]:
        return None
    return dict(
        previous_cross=previous.isoformat(), cross=current.isoformat(),
        previous_price=float(lows.loc[previous]), price=float(lows.loc[current]),
        previous_dif=float(dif.loc[previous]), dif=float(dif.loc[current]),
    )


def divergence(bars, dif=None):
    if len(bars) < 35:
        return None
    if dif is None:
        dif = macd_dif(bars.Close)
    direction = macd_above_signal(dif)
    crosses = [i for i in range(1, len(bars)) if direction.iloc[i] != direction.iloc[i - 1]]
    if len(crosses) < 4:
        return None
    old_start, old_cross, start, cross = crosses[-4:]
    bullish = bool(direction.iloc[cross])
    prices = bars.Low if bullish else bars.High
    extreme = pd.Series.min if bullish else pd.Series.max
    previous_price = float(extreme(prices.iloc[old_start:old_cross + 1]))
    current_price = float(extreme(prices.iloc[start:cross + 1]))
    previous_dif, current_dif = float(dif.iloc[old_cross]), float(dif.iloc[cross])
    if bullish:
        match = current_price < previous_price and current_dif > previous_dif
    else:
        match = current_price > previous_price and current_dif < previous_dif
    if not match:
        return None
    return dict(side="bottom" if bullish else "top",
                previous_cross=bars.index[old_cross].isoformat(),
                cross=bars.index[cross].isoformat(), previous_price=previous_price,
                price=current_price, previous_dif=previous_dif, dif=current_dif)


def main():
    from tdxaidata import tqs
    import re

    period, output, *as_of = sys.argv[1:]
    now = datetime.fromisoformat(as_of[0]) if as_of else datetime.now()
    calendar = tqs.get_trading_dates(
        "SH", (now - timedelta(days=50)).strftime("%Y%m%d"),
        (now + timedelta(days=10)).strftime("%Y%m%d"),
    )
    if not isinstance(calendar, list) or not calendar:
        raise RuntimeError("Trading calendar unavailable")
    trading_days = pd.to_datetime(calendar, format="%Y%m%d")
    if period not in ("1d", "1w"):
        today = pd.Timestamp(now.date())
        night_start = today if now.hour >= 20 else today - pd.Timedelta(days=1)
        if (today not in trading_days if 3 <= now.hour < 20 else night_start not in trading_days):
            return
    settled = [day for day in trading_days if day.date() < now.date()
               or (day.date() == now.date() and now.hour >= 15)]
    if not settled:
        return
    cutoff = settled[-1]
    if period in ("1d", "1w") and cutoff.date() != now.date():
        return
    if period == "1w":
        week = cutoff.to_period("W-FRI")
        week_days = trading_days[trading_days.to_period("W-FRI") == week]
        if cutoff != week_days[-1]:
            return
    latest = now.replace(second=0, microsecond=0) - timedelta(minutes=1)
    end = cutoff.strftime("%Y%m%d") if period in ("1d", "1w") else latest.strftime("%Y%m%d%H%M%S")
    symbols = {}
    for item in tqs.get_stock_list("92", 1):
        key = re.sub(r"\d{3,4}\.", "L8.", item["Code"])
        if key != item["Code"]:
            symbols[key] = re.sub(r"\d{3,4}$", "", item["Name"])
    if not symbols:
        raise RuntimeError("No TDX futures products")
    result = {"period": period, "updated_at": now.isoformat(timespec="seconds"),
              "eligible": 0, "bottom": [], "top": [], "dif_bottom": [], "dif_top": [], "bars": {}}
    codes = list(symbols)
    fields = ["Open", "High", "Low", "Close", "Volume"]
    for start in range(0, len(codes), 48):
        batch = codes[start:start+48]
        data = tqs.get_market_data(field_list=fields, stock_list=batch,
                                   period=PERIODS[period], count=400 if period == "1w" else 240,
                                   end_time=end, fill_data=False)
        if not isinstance(data, dict) or not all(isinstance(data.get(x), pd.DataFrame) for x in fields):
            raise RuntimeError(f"Missing {period} futures bars")
        for code in batch:
            if not all(code in data[field] for field in fields):
                continue
            bars = pd.DataFrame({field: data[field][code] for field in fields}).dropna()
            bars = bars[bars.apply(lambda column: column.map(math.isfinite)).all(axis=1)]
            bars.index = pd.to_datetime(bars.index.astype(str), format="mixed")
            bars = bars.sort_index().loc[:cutoff if period in ("1d", "1w") else latest]
            if period == "120m":
                bars = two_hour_bars(bars, trading_days)
            if period == "1w":
                weeks = bars.groupby(bars.index.to_period("W-FRI"))
                bars = weeks.agg(Open=("Open", "first"), High=("High", "max"),
                                 Low=("Low", "min"), Close=("Close", "last"), Volume=("Volume", "sum"))
                bars.index = bars.index.to_timestamp(how="end").normalize()
            result["bars"][code] = [
                {"date": timestamp.isoformat(), **{key.lower(): float(value) for key, value in row.items()}}
                for timestamp, row in bars.tail(240).iterrows()
            ]
            if len(bars) < 35:
                continue
            result["eligible"] += 1
            dif = macd_dif(bars.Close)
            for side, early in (
                ("dif_bottom", dif_bottom_since_golden_cross(bars.Low, dif)),
                ("dif_top", dif_divergence(bars.High, dif, bullish=False)),
            ):
                if early:
                    result[side].append(dict(symbol=code, name=symbols[code], **early))
            signal = divergence(bars, dif)
            if signal:
                result[signal["side"]].append(dict(symbol=code, name=symbols[code], **signal))
    if not result["eligible"]:
        raise RuntimeError(f"No eligible {period} futures series")
    for side in ("bottom", "top", "dif_bottom", "dif_top"):
        result[side].sort(key=lambda row: row["cross"], reverse=True)
    path = Path(output)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as temp:
        json.dump(result, temp, ensure_ascii=False, allow_nan=False)
    Path(temp.name).replace(path)


if __name__ == "__main__":
    main()
