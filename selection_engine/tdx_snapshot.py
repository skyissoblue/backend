"""Selection rows from a published, dated Tongdaxin snapshot."""
import os

import pandas as pd

from . import database


def load_stocks():
    frame = pd.read_parquet(os.environ["TDX_INDICATORS_FILE"])
    target = pd.Timestamp(os.environ["TDX_TARGET_DATE"])
    frame = frame.loc[pd.to_datetime(frame.date).eq(target)].copy()
    if frame.empty:
        raise RuntimeError("no TDX rows for the configured trading date")
    frame["code"] = frame.symbol.str.replace(r"^(sh|sz|bj)|\.(SH|SZ|BJ)$", "", regex=True)
    if not frame.code.str.fullmatch(r"[0-9]{6}").all() or frame.code.duplicated().any():
        raise ValueError("invalid or ambiguous codes in TDX snapshot")
    metadata = {row["code"]: row for row in database.load_stocks()}
    columns = ["close", "weekly_ma10", "weekly_deviation", "rps_250", "volume_ratio",
               *[f"daily_ma{n}" for n in (5, 10, 20, 60, 120, 250)],
               *[f"rps_{n}" for n in (5, 20, 60, 120, 200)]]
    values = frame[["code"] + [key for key in columns if key in frame]]
    rows = []
    for row in values.astype(object).where(values.notna(), None).to_dict("records"):
        meta = metadata.get(row["code"], {})
        rows.append({**row, "name": meta.get("name", row["code"]), "board": meta.get("board"),
                     "industry": meta.get("industry"), "trade_date": target.date().isoformat()})
    return rows
