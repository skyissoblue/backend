"""Read raw daily bars from a Tongdaxin vipdoc directory."""
from __future__ import annotations

import re
from pathlib import Path
from struct import Struct

import pandas as pd

_RECORD = Struct("<IIIIIfII")
_COLUMNS = ["date", "open", "high", "low", "close", "volume", "amount"]


def is_qualified(symbol: str) -> bool:
    return re.fullmatch(r"(sh|sz|bj)[0-9]{6}", symbol) is not None


def qualify(symbol: str) -> str:
    match = re.fullmatch(r"(sh|sz|bj)?([0-9]{6})", symbol.lower())
    if match is None:
        raise ValueError("invalid TDX symbol")
    market, code = match.groups()
    if market is None:
        if code.startswith(("4", "8", "92")):
            market = "bj"
        elif code.startswith(("5", "6")):
            market = "sh"
        else:
            market = "sz"
    return f"{market}{code}"


def load(vipdoc: Path, symbol: str) -> pd.DataFrame:
    qualified = qualify(symbol)
    market, code = qualified[:2], qualified[2:]
    path = vipdoc / market / "lday" / f"{qualified}.day"
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return pd.DataFrame(columns=_COLUMNS)
    if len(data) % _RECORD.size:
        raise ValueError(f"incomplete TDX daily record for {market}{code}")
    rows = [
        (str(day), op / 100, hi / 100, lo / 100, cl / 100, volume, amount)
        for day, op, hi, lo, cl, amount, volume, _ in _RECORD.iter_unpack(data)
    ]
    frame = pd.DataFrame(rows, columns=_COLUMNS)
    frame["date"] = pd.to_datetime(frame["date"], format="%Y%m%d")
    return frame.drop_duplicates("date", keep="last").sort_values("date").reset_index(drop=True)
