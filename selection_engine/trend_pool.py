"""Persist daily observations for the fixed three-RPS trend screen."""
from __future__ import annotations

import argparse
from datetime import date
from os import getenv
from pathlib import Path
import re
import sys

import numpy as np
import pandas as pd

from .database import connection

STRATEGY = "rps60-120-200-gt87-close-gt-ma5w-gt-ma10w-v1"
ETF_STRATEGY = f"{STRATEGY}-etf"
DUAL_STRATEGY = "rps20-60-gt85-ma5w-gt-ma10w-gt-ma20w-v1"
DUAL_ETF_STRATEGY = f"{DUAL_STRATEGY}-etf"
WEEKLY_STRATEGY = "rps60-gt85-ma5w-gt-ma10w-gt-ma20w-above-long-v1"
WEEKLY_ETF_STRATEGY = f"{WEEKLY_STRATEGY}-etf"
WEEKLY_STRATEGIES = (WEEKLY_STRATEGY, WEEKLY_ETF_STRATEGY)
FIELDS = ["rps200", "rps_120", "rps_60", "close", "ma5w", "ma10w"]
DUAL_FIELDS = ["rps20", "rps60", "close", "ma5w", "ma10w", "ma20w"]


def exit_day_metrics(rows: list[dict], day: date) -> list[dict]:
    folder = Path(getenv("TDX_DATASET_DIR", "/data/qfq-kline-data"))
    target = pd.Timestamp(day)
    snapshot_path = folder / "selection-latest.parquet"
    ranks = {}
    if snapshot_path.is_file():
        snapshot = pd.read_parquet(snapshot_path, columns=["date", "symbol", "rps_20", "rps_60"])
        ranks = snapshot.loc[snapshot.date.eq(target)].set_index("symbol").to_dict("index")
    periods = (5, 10, 20, 60, 120, 200)
    output = []
    for row in rows:
        code, exchange = row["symbol"].split(".")
        symbol = exchange.lower() + code
        metrics = {"close": None, "rps20": None, "rps60": None}
        metrics.update({f"ma{period}w": None for period in periods})
        path = folder / "qfq" / f"{symbol}.parquet"
        if path.is_file():
            close = (pd.read_parquet(path, columns=["date", "close"])
                     .set_index("date").close.sort_index().loc[:target].dropna())
            if not close.empty and close.index[-1] == target:
                metrics["close"] = float(close.iloc[-1])
                weekly = close.groupby(close.index.to_period("W-FRI")).last()
                for period in periods:
                    if len(weekly) >= period:
                        metrics[f"ma{period}w"] = float(weekly.iloc[-period:].mean())
        for field in ("rps20", "rps60"):
            value = ranks.get(symbol, {}).get(f"rps_{field[3:]}")
            if value is not None and np.isfinite(value):
                metrics[field] = float(value)
        output.append({**row, **metrics, "trade_date": day})
    return output


def read_history(day: date | None = None, *, strategy: str = STRATEGY) -> dict:
    dual = strategy in (DUAL_STRATEGY, DUAL_ETF_STRATEGY, *WEEKLY_STRATEGIES)
    table = "trend_pool_dual_member" if dual else "trend_pool_member"
    order = "m.rps60 DESC, m.rps20 DESC" if dual else "m.rps200 DESC"
    with connection() as conn:
        cursor = conn.cursor(dictionary=True)
        try:
            cursor.execute(
                "SELECT trade_date, eligible_count, matched_count FROM trend_pool_snapshot "
                "WHERE strategy=%s ORDER BY trade_date DESC", (strategy,),
            )
            history = cursor.fetchall()
            if not history:
                return {"history": [], "members": [], "exited": []}
            days = [row["trade_date"] for row in history]
            selected = days[0] if day is None else day
            if selected not in days:
                raise LookupError("trend pool date not found")
            index = days.index(selected)
            previous = days[index + 1] if index + 1 < len(days) else None
            cursor.execute(
                f"SELECT m.*, COALESCE(s.name,m.symbol) AS name, s.industry FROM {table} m "
                "LEFT JOIN stocks s ON s.code=LEFT(m.symbol,6) "
                f"WHERE m.strategy=%s AND m.trade_date IN (%s,%s) ORDER BY {order}, m.symbol",
                (strategy, selected, previous),
            )
            rows = cursor.fetchall()
        finally:
            cursor.close()
    current = [row for row in rows if row["trade_date"] == selected]
    prior = [row for row in rows if row["trade_date"] == previous]
    current_codes = {row["symbol"] for row in current}
    prior_codes = {row["symbol"] for row in prior}
    for row in current:
        row["is_new"] = previous is not None and row["symbol"] not in prior_codes
    exited = [row for row in prior if row["symbol"] not in current_codes]
    if strategy == WEEKLY_STRATEGY and exited:
        exited = exit_day_metrics(exited, selected)
    return {"history": history, "date": selected, "previous": previous,
            "members": current, "exited": exited}


def save_snapshot(day: date, rows: pd.DataFrame, eligible: int, *, strategy: str = STRATEGY) -> int:
    dual = strategy in (DUAL_STRATEGY, DUAL_ETF_STRATEGY, *WEEKLY_STRATEGIES)
    table = "trend_pool_dual_member" if dual else "trend_pool_member"
    prices = rows[DUAL_FIELDS if dual else FIELDS].apply(pd.to_numeric, errors="raise")
    if dual:
        valid = (
            prices.rps60.gt(85)
            & prices.rps60.le(100)
            & prices.ma5w.gt(prices.ma10w)
            & prices.ma10w.gt(prices.ma20w)
        )
        if strategy in WEEKLY_STRATEGIES:
            valid &= rows[["ma60w", "ma120w", "ma200w"]].lt(prices.ma5w, axis=0).all(axis=1)
        else:
            valid &= prices.rps20.gt(85) & prices.rps20.le(100)
    else:
        valid = (
            prices[["rps200", "rps_120", "rps_60"]].gt(87).all(axis=1)
            & prices[["rps200", "rps_120", "rps_60"]].le(100).all(axis=1)
            & prices.close.gt(prices.ma5w)
            & prices.ma5w.gt(prices.ma10w)
            & prices.ma10w.gt(0)
        )
    required = prices.drop(columns="rps20") if strategy in WEEKLY_STRATEGIES else prices
    if (eligible <= 0 or eligible < len(rows) or not np.isfinite(required).all().all()
            or not valid.all() or rows.symbol.duplicated().any()
            or not all(isinstance(s, str) and re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)", s) for s in rows.symbol)):
        raise ValueError("invalid trend pool snapshot")
    with connection() as conn:
        cursor = conn.cursor()
        try:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS trend_pool_snapshot (
                    strategy VARCHAR(80) NOT NULL, trade_date DATE NOT NULL,
                    eligible_count INT NOT NULL, matched_count INT NOT NULL,
                    PRIMARY KEY (strategy, trade_date)
                ) ENGINE=InnoDB
            """)
            if dual:
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS trend_pool_dual_member (
                        strategy VARCHAR(80) NOT NULL, trade_date DATE NOT NULL,
                        symbol VARCHAR(12) NOT NULL, rps20 DOUBLE NULL, rps60 DOUBLE NOT NULL,
                        close_price DOUBLE NOT NULL, ma5w DOUBLE NOT NULL, ma10w DOUBLE NOT NULL,
                        ma20w DOUBLE NOT NULL,
                        PRIMARY KEY (strategy, trade_date, symbol),
                        FOREIGN KEY (strategy, trade_date)
                            REFERENCES trend_pool_snapshot (strategy, trade_date)
                    ) ENGINE=InnoDB
                """)
            else:
                cursor.execute("""
                CREATE TABLE IF NOT EXISTS trend_pool_member (
                    strategy VARCHAR(80) NOT NULL, trade_date DATE NOT NULL,
                    symbol VARCHAR(12) NOT NULL, rps200 DOUBLE NOT NULL,
                    rps120 DOUBLE NOT NULL, rps60 DOUBLE NOT NULL,
                    close_price DOUBLE NOT NULL, ma5w DOUBLE NOT NULL, ma10w DOUBLE NOT NULL,
                    PRIMARY KEY (strategy, trade_date, symbol),
                    FOREIGN KEY (strategy, trade_date)
                        REFERENCES trend_pool_snapshot (strategy, trade_date)
                ) ENGINE=InnoDB
            """)
            cursor.execute("""
                INSERT INTO trend_pool_snapshot VALUES (%s,%s,%s,%s)
                ON DUPLICATE KEY UPDATE eligible_count=VALUES(eligible_count),
                    matched_count=VALUES(matched_count)
            """, (strategy, day, eligible, len(rows)))
            cursor.execute(f"DELETE FROM {table} WHERE strategy=%s AND trade_date=%s",
                           (strategy, day))
            members = [
                (strategy, day, symbol, *(float(v) if np.isfinite(v) else None for v in metrics))
                for symbol, metrics in zip(rows.symbol, prices.itertuples(index=False, name=None))
            ]
            if members:
                cursor.executemany(f"INSERT INTO {table} VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", members)
            cursor.execute(f"SELECT COUNT(*) FROM {table} WHERE strategy=%s AND trade_date=%s",
                           (strategy, day))
            if cursor.fetchone()[0] != len(rows):
                raise RuntimeError("trend pool row count mismatch")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--through", required=True, type=date.fromisoformat)
    parser.add_argument("--eligible", required=True, type=int)
    args = parser.parse_args()
    count = save_snapshot(args.through, pd.read_csv(sys.stdin), args.eligible)
    print(f"{args.through}: {count} matches, {args.eligible} eligible")


if __name__ == "__main__":
    main()
