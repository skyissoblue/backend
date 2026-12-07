"""Compute indicators from an existing, immutable TDX data snapshot."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from . import indicators
from .tdx_import import load_official_qfq

RPS_WINDOWS = (5, 20, 60, 120, 200)


def calculate(dataset: Path, output: Path) -> dict:
    manifest = json.loads((dataset / "report.json").read_text(encoding="utf-8"))
    target = pd.Timestamp(manifest["target"])
    listing = pd.read_parquet(dataset / "universe.parquet")
    output.mkdir(parents=True, exist_ok=False)
    counts = {"indicators_ready": 0}
    errors = []
    metrics = []
    for symbol, asset_type in listing[["symbol", "asset_type"]].itertuples(index=False, name=None):
        row = {"symbol": symbol, "asset_type": asset_type, "date": pd.NaT, "close": np.nan,
               "weekly_ma10": None, "weekly_deviation": None, "return_250": None,
               "adjustment_ready": False}
        for window in (5, 10, 20, 60, 120, 250):
            row[f"daily_ma{window}"] = None
        for window in RPS_WINDOWS:
            row[f"return_{window}"] = np.nan
        try:
            adjusted = load_official_qfq(dataset / "qfq", symbol, target)
            latest = adjusted.date.iloc[-1]
            row.update(date=latest, close=adjusted.close.iloc[-1], adjustment_ready=True)
            for window in (5, 10, 20, 60, 120, 250):
                if len(adjusted) >= window:
                    row[f"daily_ma{window}"] = indicators.calc_period_ma(adjusted, window)
            try:
                row["weekly_ma10"] = indicators.calc_weekly_ma10(adjusted)
                row["weekly_deviation"] = indicators.calc_ma_deviation_weekly(adjusted)
            except ValueError:
                pass
            if latest == target and len(adjusted) >= 250 and adjusted.close.iloc[-250] > 0:
                row["return_250"] = adjusted.close.iloc[-1] / adjusted.close.iloc[-250] - 1
            if latest == target:
                for window in RPS_WINDOWS:
                    if len(adjusted) > window:
                        row[f"return_{window}"] = adjusted.close.iloc[-1] / adjusted.close.iloc[-window - 1] - 1
            counts["indicators_ready"] += 1
        except Exception as error:
            errors.append({"symbol": symbol, "stage": "adjusted", "error": str(error)})
        metrics.append(row)
    snapshot = pd.DataFrame(metrics)
    coverage = {}
    for window in (*RPS_WINDOWS, 250):
        returns = f"return_{window}"
        snapshot[returns] = pd.to_numeric(snapshot[returns])
        groups = snapshot.groupby("asset_type")[returns]
        snapshot[f"rps_{window}"] = groups.rank(method="average", pct=True) * 100
        coverage[f"rps_{window}"] = groups.count().to_dict()
    snapshot.to_parquet(output / "indicators.parquet", index=False)
    stocks = snapshot.loc[snapshot.asset_type.eq("stock")]
    breadth = {}
    for key in ("weekly_ma10", "daily_ma250"):
        eligible = stocks.loc[stocks.date.eq(target) & stocks[key].notna()]
        matched = eligible.loc[eligible.close.gt(eligible[key])]
        matched.to_csv(output / f"above_{key}.csv", index=False)
        breadth[key] = {"universe": len(stocks), "eligible": len(eligible), "above": len(matched),
                        "ratio": len(matched) / len(eligible) if len(eligible) else None}
    report = {"target": target.date().isoformat(), "price_source": "tdx_official_qfq",
              **counts, "breadth": breadth, "rps_coverage": coverage, "errors": errors}
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, default=str), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(calculate(args.dataset, args.output), ensure_ascii=False))


if __name__ == "__main__":
    main()
