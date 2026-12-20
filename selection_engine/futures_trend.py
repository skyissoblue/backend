"""Build and publish the daily trend screen for configured TDX futures series."""
import argparse
from datetime import date
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

import pandas as pd


def screen(closes: pd.DataFrame, catalog: dict[str, str], day: date) -> dict:
    cutoff = pd.Timestamp(day)
    closes = closes.copy()
    closes.index = pd.to_datetime(closes.index.astype(str), format="mixed").normalize()
    closes = closes.loc[closes.index <= cutoff].sort_index()
    result = {"date": day.isoformat(), "long": [], "short": [],
              "total": len(catalog), "eligible": 0}
    for symbol, name in sorted(catalog.items()):
        if symbol not in closes.columns:
            continue
        close = closes[symbol].dropna()
        if close.empty or close.index[-1] != cutoff:
            continue
        weeks = close.groupby(close.index.to_period("W-FRI")).last()
        if len(weeks) < 20:
            continue
        ma5, ma10, ma20 = (float(weeks.tail(n).mean()) for n in (5, 10, 20))
        result["eligible"] += 1
        direction = "long" if ma5 > ma10 > ma20 else "short" if ma5 < ma10 < ma20 else None
        if direction:
            result[direction].append(dict(symbol=symbol, name=name, ma5=ma5, ma10=ma10, ma20=ma20))
    return result


def main():
    from tdxaidata import tqs

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--day", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    day = args.day.strftime("%Y%m%d")
    calendar = tqs.get_trading_dates("SH", day, day)
    if not isinstance(calendar, list):
        raise RuntimeError("Futures refresh could not verify the trading calendar")
    if day not in calendar:
        return
    if args.catalog == Path("-"):
        contracts = tqs.get_stock_list("92", 1)
        catalog = {}
        for item in contracts:
            match = re.fullmatch(r"([A-Z-]+)\d{3,4}\.(DCE|CZC|SHF|CFF|GFE|INE)", item["Code"])
            if match:
                product, exchange = match.groups()
                catalog[f"{product}L8.{exchange}"] = re.sub(r"\d{3,4}$", "", item["Name"])
    else:
        catalog = json.loads(args.catalog.read_text(encoding="utf-8"))
    if not isinstance(catalog, dict) or not catalog:
        raise ValueError("Expected a nonempty mapping of continuous TDX symbols to names")
    frames = []
    symbols = list(catalog)
    for offset in range(0, len(symbols), 48):
        response = tqs.get_market_data(
            field_list=["Close"], stock_list=symbols[offset:offset + 48],
            period="1d", end_time=day, count=130, fill_data=False,
        )
        frame = response.get("Close") if isinstance(response, dict) else None
        if not isinstance(frame, pd.DataFrame) or frame.empty:
            raise RuntimeError(f"Missing daily closes for batch starting at {offset}")
        frames.append(frame)
    result = screen(pd.concat(frames, axis=1), catalog, args.day)
    if not result["eligible"]:
        raise RuntimeError("No futures contracts have enough current weekly data")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=args.output.parent, delete=False) as target:
        json.dump(result, target, ensure_ascii=False, allow_nan=False)
    Path(target.name).replace(args.output)


if __name__ == "__main__":
    main()
