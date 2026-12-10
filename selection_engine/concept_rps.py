"""Rank Tongdaxin concept indices using the official daily archive."""
from datetime import date, datetime
from functools import lru_cache
import json
from pathlib import Path
import re

import numpy as np
import pandas as pd

WINDOWS = (5, 10, 20, 50)
BAR = np.dtype({
    "names": ["day", "close", "amount"],
    "formats": ["<u4", "<u4", "<f4"],
    "offsets": [0, 16, 20],
    "itemsize": 32,
})


@lru_cache(maxsize=1)
def _archive(directory: Path, catalog: Path, revision: tuple, intraday: Path | None):
    entries = {}
    updates = {}
    if intraday is not None and intraday.is_file():
        frame = pd.read_parquet(intraday)
        updates = {code: rows for code, rows in frame.groupby("code")}
    for item in json.loads(catalog.read_text(encoding="utf-8-sig")):
        match = re.fullmatch(r"([0-9]{6})\.(SH|SZ|BJ)", item["Code"])
        if not match:
            continue
        code, exchange = match.groups()
        market = exchange.lower()
        path = directory / market / "lday" / f"{market}{code}.day"
        size = path.stat().st_size if path.is_file() else 0
        if not size or size % BAR.itemsize:
            continue
        bars = np.fromfile(path, dtype=BAR)
        if code in updates:
            extra = np.empty(len(updates[code]), dtype=BAR)
            for field in BAR.names:
                extra[field] = updates[code][field]
            bars = np.concatenate((bars, extra[extra["day"] > bars["day"].max()]))
        dates, indices = np.unique(bars["day"][::-1], return_index=True)
        bars = bars[len(bars) - 1 - indices]
        entries[code] = (item["Name"], dates, bars)
    all_days = np.unique(np.concatenate([entry[1] for entry in entries.values()])) if entries else []
    return entries, {int(day): datetime.strptime(str(day), "%Y%m%d").date().isoformat() for day in all_days}


def read_ranking(directory: Path, catalog: Path, requested: date | None = None, *, intraday: Path | None = None):
    if intraday is None:
        intraday = catalog.with_name("concept-intraday.parquet")
    revision = (
        catalog.stat().st_mtime_ns,
        intraday.stat().st_mtime_ns if intraday is not None and intraday.is_file() else None,
        *(
        (directory / market / "lday").stat().st_mtime_ns
        if (directory / market / "lday").is_dir() else None
        for market in ("sh", "sz", "bj")
    ))
    entries, days = _archive(directory, catalog, revision, intraday)
    if not days:
        return {"date": None, "dates": [], "rows": []}
    day = int(requested.strftime("%Y%m%d")) if requested else max(days)
    if day not in days:
        raise LookupError("concept index trading date not available")
    rows = []
    for code, (name, dates, bars) in entries.items():
        pos = int(dates.searchsorted(day))
        if pos >= len(bars) or dates[pos] != day:
            continue
        close = float(bars["close"][pos])
        if close <= 0:
            continue
        amount = float(bars["amount"][pos])
        row = {"code": code, "name": name, "amount": amount if np.isfinite(amount) and amount >= 0 else None}
        for period in (1, *WINDOWS):
            previous = float(bars["close"][pos - period]) if pos >= period else 0
            row["change" if period == 1 else f"rps{period}"] = (close / previous - 1) * 100 if previous > 0 else None
        rows.append(row)
    if rows:
        frame = pd.DataFrame(rows)
        keys = [f"rps{period}" for period in WINDOWS]
        frame[keys] = frame[keys].rank(pct=True) * 100
        rows = frame.astype(object).where(frame.notna(), None).to_dict("records")
    return {"date": days[day], "dates": list(days.values()), "rows": rows}
