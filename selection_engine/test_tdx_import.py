from struct import pack

import pandas as pd

from selection_engine.tdx_import import build
from selection_engine.tdx_indicators import calculate


def test_short_history_and_missing_factors_do_not_block_raw_import(tmp_path):
    directory = tmp_path / "vipdoc" / "bj" / "lday"
    directory.mkdir(parents=True)
    bars = pack("<IIIIIfII", 20261203, 1000, 1000, 1000, 1000, 10000, 1000, 0)
    bars += pack("<IIIIIfII", 20261204, 600, 600, 600, 600, 6000, 1000, 0)
    for symbol in ("bj920178", "bj920179"):
        (directory / f"{symbol}.day").write_bytes(bars)
    universe = tmp_path / "universe.csv"
    universe.write_text("symbol,asset_type\nbj920178,stock\nbj920179,stock\n")
    factors = tmp_path / "factors.csv"
    factors.write_text("symbol,date,factor\nbj920178,2026-12-03,1\nbj920178,2026-12-04,2\n")
    output = tmp_path / "output"
    official = tmp_path / "official"
    official.mkdir()
    pd.DataFrame({
        "date": pd.bdate_range(end="2026-12-04", periods=6),
        **{key: [5.0, 5.1, 5.15, 5.2, 5.25, 6.0] for key in ("open", "high", "low", "close")},
        "volume": 1000, "amount": 10000,
    }).to_parquet(official / "bj920178.parquet")
    report = build(directory.parent.parent, universe, official, output, "2026-12-04", factor_file=factors)
    assert report["success"] == 2
    assert report["qfq_imported"] == 1
    assert not (output / "indicators.parquet").exists()
    assert (output / "raw" / "bj920179.parquet").exists()
    assert pd.read_parquet(output / "qfq" / "bj920178.parquet").close.tail(2).tolist() == [5.25, 6]
    calculated = tmp_path / "calculated"
    report = calculate(output, calculated)
    assert report["breadth"]["weekly_ma10"] == {"universe": 2, "eligible": 0, "above": 0, "ratio": None}
    assert report["indicators_ready"] == 1
    metrics = pd.read_parquet(calculated / "indicators.parquet").set_index("symbol")
    assert metrics.weekly_ma10.isna().all()
    assert metrics.loc["bj920178", "adjustment_ready"]
    assert not metrics.loc["bj920179", "adjustment_ready"]
    assert pd.isna(metrics.loc["bj920179", "close"])
    assert round(metrics.loc["bj920178", "return_5"], 8) == 0.2
    assert metrics.loc["bj920178", "rps_5"] == 100
    assert metrics.rps_20.isna().all()
    assert report["rps_coverage"]["rps_5"] == {"stock": 1}
    assert len(pd.read_parquet(output / "adjustment_factors.parquet")) == 2
