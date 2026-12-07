"""On-demand Tongdaxin snapshots, separate from the daily dataset."""
from __future__ import annotations

from threading import Lock

import pandas as pd

_lock = Lock()
_client = None


def snapshot(code: str) -> dict:
    global _client
    if not (len(code) == 6 and code.isascii() and code.isdecimal()):
        raise ValueError("invalid stock code")
    # This standard-market adapter must not guess routing for Beijing codes.
    if code.startswith(("4", "8", "92")):
        raise ValueError("Beijing realtime routing is not configured")
    from mootdx.quotes import Quotes

    with _lock:
        if _client is None:
            _client = Quotes.factory(market="std", heartbeat=True, timeout=5)
        try:
            frame = _client.quotes(symbol=[code])
        except Exception:
            _client = None
            raise
    if frame is None or frame.empty or "code" not in frame:
        raise LookupError("no quote received")
    matched = frame.loc[frame.code.astype(str).str.zfill(6) == code]
    if matched.empty:
        raise LookupError("quote symbol mismatch")
    quote = matched.iloc[0]
    if pd.isna(quote.get("price")) or not 0 < float(quote["price"]) < float("inf"):
        raise LookupError("no valid quote received")
    fields = ("price", "last_close", "open", "high", "low", "amount", "servertime")
    return {
        "code": code,
        "source": "tdx",
        "received_at": pd.Timestamp.now(tz="UTC").isoformat(),
        **{key: quote[key].item() if hasattr(quote[key], "item") else quote[key]
           for key in fields if key in quote and pd.notna(quote[key])},
    }
