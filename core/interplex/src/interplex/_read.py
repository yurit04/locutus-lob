"""Readers of the history. Local only, never the network."""

from __future__ import annotations

import datetime as dt

import polars as pl

from ._config import HORIZONS, NS, Settings, load_settings
from ._history import INDEX_SCHEMA, KALSHI_SCHEMA, KALSHI_SERIES, QUOTE_SCHEMA
from ._store import read_days, to_ns, used_bytes

When = dt.date | int


def _load(folder: str, schema: dict, column: str, start: When, end: When, settings) -> pl.DataFrame:
    a, b = to_ns(start), to_ns(end)
    frame = read_days((settings or load_settings()).root / folder, a, b)
    if frame is None:
        return pl.DataFrame(schema=schema)
    return frame.filter(pl.col(column).is_between(a, b, closed="left"))


def load_index(
    asset: str, start: When, end: When, *, settings: Settings | None = None
) -> pl.DataFrame:
    """`ts, avg, fresh`: at second `ts`, the mean of the 60 index prices in (ts - 60 s, ts].

    This is the settlement statistic itself, not the price. `fresh` is False when some of the 60
    prices were missing. The public feed shows a value 1 to 2 s after `ts`.
    """
    return _load(f"index/{asset}", INDEX_SCHEMA, "ts", start, end, settings)


def load_windows(
    asset: str, horizon: str, start: When, end: When, *, settings: Settings | None = None
) -> pl.DataFrame:
    """`window, close, strike, settle, up`: windows starting in [start, end), times in ns.

    Strike and settlement are the averages one second before the window's start and end; a tie is Up.
    Windows without a complete average at both ends are left out.
    """
    a, b, step = to_ns(start), to_ns(end), HORIZONS[horizon] * NS
    index = load_index(asset, a - NS, b + step, settings=settings).filter("fresh")
    stamps = index.select(pl.col("ts") + NS, "avg")
    return (
        stamps.filter(pl.col("ts") % step == 0, pl.col("ts").is_between(a, b, closed="left"))
        .rename({"ts": "window", "avg": "strike"})
        .with_columns(close=pl.col("window") + step)
        .join(stamps.rename({"ts": "close", "avg": "settle"}), on="close")
        .select("window", "close", "strike", "settle", up=pl.col("settle") >= pl.col("strike"))
        .sort("window")
    )


def load_quotes(
    asset: str, horizon: str, start: When, end: When, *, settings: Settings | None = None
) -> pl.DataFrame:
    """`window, ts_label, ts_known, bid, ask` of Up, one row a minute, windows in [start, end).

    Use `ts_known`. The API's own label is a minute early: using it leaks the future.
    """
    return _load(f"quotes/{asset}-{horizon}", QUOTE_SCHEMA, "window", start, end, settings)


def load_kalshi_trades(start: When, end: When, *, settings: Settings | None = None) -> pl.DataFrame:
    """`window, ts, price, size, side` of Kalshi's 15-minute BTC contract, windows in [start, end).

    Same strike and settlement as Polymarket US's 15-minute window. `side` is the taker's.
    """
    return _load(f"kalshi/{KALSHI_SERIES}", KALSHI_SCHEMA, "window", start, end, settings)


def status(*, settings: Settings | None = None) -> pl.DataFrame:
    """`data, first, last, files, gb`: one row per history series and live feed."""
    root, rows = (settings or load_settings()).root, []
    for kind in ("index", "quotes", "kalshi", "live"):
        for folder in sorted((root / kind).glob("*")):
            names = sorted(p.stem if p.is_file() else p.name for p in folder.glob("20*"))
            if names:
                files = sum(1 for p in folder.rglob("*") if p.is_file())
                rows.append((f"{kind}/{folder.name}", names[0], names[-1], files,
                             used_bytes(folder) / 1e9))  # fmt: skip
    schema = {"data": pl.String, "first": pl.String, "last": pl.String, "files": pl.Int64,
              "gb": pl.Float64}  # fmt: skip
    return pl.DataFrame(rows, schema=schema, orient="row")
