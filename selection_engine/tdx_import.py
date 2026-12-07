"""Build a dated dataset from TDX raw files and official front-adjusted bars."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from . import tdx_daily


def load_official_qfq(directory: Path, symbol: str, target: pd.Timestamp) -> pd.DataFrame:
    columns = ["date", "open", "high", "low", "close", "volume", "amount"]
    bars = pd.read_parquet(directory / f"{symbol}.parquet", columns=columns)
    bars["date"] = pd.to_datetime(bars["date"]).dt.normalize()
    if bars.date.isna().any() or bars.date.duplicated().any() or bars.date.gt(target).any():
        raise ValueError("invalid dates for the requested QFQ snapshot")
    bars[columns[1:]] = bars[columns[1:]].apply(pd.to_numeric, errors="raise")
    if bars.empty or not np.isfinite(bars[columns[1:]]).all().all() or bars.close.le(0).any():
        raise ValueError("invalid official QFQ bars")
    return bars.sort_values("date").reset_index(drop=True)


def build(vipdoc: Path, universe: Path, official_qfq: Path, output: Path, through: str,
          *, factor_file: Path | None = None) -> dict:
    target = pd.Timestamp(through).normalize()
    listing = pd.read_csv(universe, dtype={"symbol": str})
    if listing.empty or listing.symbol.duplicated().any() or not listing.asset_type.isin(["stock", "etf"]).all():
        raise ValueError("expected unique symbols with asset_type stock or etf")
    if not listing.symbol.map(lambda s: isinstance(s, str) and tdx_daily.is_qualified(s)).all():
        raise ValueError("expected market-qualified symbols such as bj920178")
    factors = None if factor_file is None else pd.read_csv(factor_file, dtype={"symbol": str})
    output.mkdir(parents=True, exist_ok=False)
    for folder in ("raw", "qfq"):
        (output / folder).mkdir()
    if factors is not None:
        factors.to_parquet(output / "adjustment_factors.parquet", index=False)
    counts = {"success": 0, "partial": 0, "failed": 0, "qfq_imported": 0}
    errors = []
    listing[["symbol", "asset_type"]].to_parquet(output / "universe.parquet", index=False)
    for symbol in listing.symbol:
        try:
            raw = tdx_daily.load(vipdoc, symbol)
            raw = raw.loc[raw.date <= target].reset_index(drop=True)
            if raw.empty:
                raise ValueError("no bars through target date")
            raw.to_parquet(output / "raw" / f"{symbol}.parquet", index=False)
            counts["success" if raw.date.iloc[-1] == target else "partial"] += 1
        except Exception as error:
            counts["failed"] += 1
            errors.append({"symbol": symbol, "stage": "raw", "error": str(error)})
        try:
            adjusted = load_official_qfq(official_qfq, symbol, target)
            adjusted.to_parquet(output / "qfq" / f"{symbol}.parquet", index=False)
            counts["qfq_imported"] += 1
        except Exception as error:
            errors.append({"symbol": symbol, "stage": "qfq_import", "error": str(error)})
    report = {"target": target.date().isoformat(), "price_source": "tdx_official_qfq",
              **counts, "errors": errors}
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("vipdoc", "universe", "official-qfq", "output"):
        parser.add_argument(f"--{option}", required=True, type=Path)
    parser.add_argument("--factors", type=Path, help="Optional audit-only CSV")
    parser.add_argument("--through", required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.vipdoc, args.universe, args.official_qfq, args.output, args.through, factor_file=args.factors), ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
