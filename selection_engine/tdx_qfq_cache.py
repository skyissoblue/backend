"""Bounded, resumable official QFQ downloads for an explicit stock list."""
from __future__ import annotations

import argparse
import math
from pathlib import Path
from datetime import date

import pandas as pd

from .tdx_daily import is_qualified

FIELDS = ("Open", "High", "Low", "Close", "Volume", "Amount")


def refresh(symbols, root, through, *, max_requests=0, fetch=None):
    target = pd.Timestamp(through)
    symbols = list(dict.fromkeys(symbols))
    if not all(is_qualified(symbol) for symbol in symbols):
        raise ValueError("expected exchange-qualified symbols")
    if max_requests < 0:
        raise ValueError("request budget must be nonnegative")
    cache = root / through.isoformat()
    missing = [symbol for symbol in symbols if not (cache / f"{symbol}.parquet").is_file()]
    result = {"cached": len(symbols) - len(missing), "missing": len(missing),
              "requests": 0, "saved": 0, "planned": min(max_requests, math.ceil(len(missing) / 24))}
    if not result["planned"]:
        return result
    if fetch is None:
        from tdxaidata import tqs
        fetch = tqs.get_market_data
    cache.mkdir(parents=True, exist_ok=True)
    for start in range(0, min(len(missing), max_requests * 24), 24):
        batch = missing[start:start + 24]
        codes = [f"{s[2:]}.{s[:2].upper()}" for s in batch]
        result["requests"] += 1
        try:
            data = fetch(field_list=list(FIELDS), stock_list=codes, period="1d",
                         dividend_type="front", count=260,
                         end_time=through.strftime("%Y%m%d"), fill_data=False)
            if not all(isinstance(data.get(field), pd.DataFrame) and not data[field].empty for field in FIELDS):
                raise ValueError("official response missing expected daily bars")
            saved = 0
            for symbol, code in zip(batch, codes):
                if not all(code in data[field] for field in FIELDS):
                    continue
                bars = pd.DataFrame({field.lower(): data[field][code] for field in FIELDS}).dropna()
                bars.index = pd.to_datetime(bars.index).normalize()
                bars = bars.sort_index()
                if bars.empty or bars.index.has_duplicates or bars.index[-1] != target:
                    continue
                bars.index.name = "date"
                tmp = cache / f"{symbol}.tmp"
                bars.reset_index().to_parquet(tmp, index=False)
                tmp.replace(cache / f"{symbol}.parquet")
                result["saved"] += 1
                saved += 1
            if not saved:
                raise ValueError("batch returned no bars for target trading day")
        except Exception as error:
            result["stopped"] = type(error).__name__
            break
    result["missing"] -= result["saved"]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", required=True, type=Path, help="Text file, one qualified symbol per line")
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--through", required=True, type=date.fromisoformat)
    parser.add_argument("--max-requests", type=int, default=0)
    args = parser.parse_args()
    symbols = args.symbols.read_text(encoding="utf-8-sig").split()
    result = refresh(symbols, args.cache, args.through, max_requests=args.max_requests)
    print(result)
    if "stopped" in result:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
