"""DBN downloads to the store's Parquet layout."""

from __future__ import annotations

import datetime as dt
import os
from collections.abc import Callable
from pathlib import Path

import databento as db
import numpy as np
import polars as pl

DAY_NS = 86_400_000_000_000
UNDEFINED = 9_223_372_036_854_775_807  # Databento's null price and null timestamp (as int64)
PRICES = ("open", "high", "low", "close")
BAR_COLUMNS = ("symbol", "instrument_id", "ts_event", *PRICES, "volume")

DEFINITION_COLUMNS = (
    "raw_symbol", "instrument_id", "ts_event", "ts_recv", "asset", "instrument_class",
    "security_type", "exchange", "currency", "activation", "expiration", "min_price_increment",
    "display_factor", "unit_of_measure", "unit_of_measure_qty", "min_price_increment_amount",
    "maturity_year", "maturity_month", "match_algorithm", "channel_id", "user_defined_instrument",
    "security_update_action",
)  # fmt: skip
_DEFINITION_FIXED = (
    "min_price_increment", "display_factor", "unit_of_measure_qty", "min_price_increment_amount",
)  # fmt: skip
Intervals = list[tuple[int, dt.date, dt.date, str]]


def day_ns(day: dt.date) -> int:
    return (day - dt.date(1970, 1, 1)).days * DAY_NS


def _series(name: str, values: np.ndarray) -> pl.Series:
    if values.dtype.kind == "S":
        return pl.Series(name, values.astype("U"))
    if name.startswith("ts_") or name in ("activation", "expiration"):
        # uint64 max is Databento's undefined timestamp
        big = values > np.uint64(UNDEFINED - 1)
        out = np.where(big, 0, values).astype(np.int64)
        return pl.Series(name, out).set(pl.Series(big), None)
    return pl.Series(name, values)


def _frame(store: db.DBNStore, columns: tuple[str, ...], keep=None) -> pl.DataFrame:
    frames = []
    for chunk in store.to_ndarray(count=1_000_000):
        if keep is not None:
            chunk = chunk[keep(chunk)]
        frames.append(pl.DataFrame([_series(c, chunk[c]) for c in columns]))
    return pl.concat(frames) if frames else pl.DataFrame()


def bars_frame(
    store: db.DBNStore,
    symbols: pl.DataFrame | None,
    resolve: Callable[[list[int], dt.date, dt.date], Intervals],
) -> pl.DataFrame:
    """Bars with the raw symbol each instrument id stood for on that day.

    `symbols` has (instrument_id, day, symbol), taken from the daily bars; ids it does not
    know, or all of them if it is None, are looked up with `resolve`.
    """
    bars = _frame(store, BAR_COLUMNS[1:])
    if bars.is_empty():
        return bars
    bars = bars.with_columns(day=pl.col("ts_event") // DAY_NS)
    if symbols is None:
        bars = bars.with_columns(symbol=pl.lit(None, pl.String))
    else:
        bars = bars.join(symbols, on=["instrument_id", "day"], how="left")
    unknown = bars.filter(pl.col("symbol").is_null())
    if not unknown.is_empty():
        epoch = dt.date(1970, 1, 1)
        first, last = unknown["day"].min(), unknown["day"].max()
        found = resolve(
            unknown["instrument_id"].unique().sort().to_list(),
            epoch + dt.timedelta(days=first),
            epoch + dt.timedelta(days=last + 1),
        )
        bars = _apply_intervals(bars, found)
    return bars.select(BAR_COLUMNS).sort("symbol", "ts_event")


def _apply_intervals(bars: pl.DataFrame, found: Intervals) -> pl.DataFrame:
    """Fill null symbols from [from, to) intervals; an id can have several over time."""
    epoch = dt.date(1970, 1, 1)
    spans = pl.DataFrame(
        [(i, (a - epoch).days, (b - epoch).days, s) for i, a, b, s in found],
        schema={
            "instrument_id": pl.UInt32,
            "day": pl.Int64,
            "until": pl.Int64,
            "found": pl.String,
        },
        orient="row",
    ).sort("day")
    return (
        bars.sort("day")
        .join_asof(spans, on="day", by="instrument_id", check_sortedness=False)
        .with_columns(
            symbol=pl.coalesce(
                "symbol", pl.when(pl.col("day") < pl.col("until")).then("found"), pl.lit("")
            )
        )
    )


def definitions_frame(store: db.DBNStore) -> pl.DataFrame:
    """One row per instrument and update; spreads keep one row, without their legs."""
    frame = _frame(store, DEFINITION_COLUMNS, keep=lambda a: a["leg_index"] == 0)
    if frame.is_empty():
        return frame
    return frame.with_columns(
        pl.when(pl.col(c) != UNDEFINED).then(pl.col(c)) for c in _DEFINITION_FIXED
    ).sort("raw_symbol", "ts_recv")


def write_parquet(frame: pl.DataFrame, path: Path) -> int:
    """Atomic: readers see the old file or the new one, never a partial one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    frame.write_parquet(
        tmp, compression="zstd", compression_level=3, row_group_size=250_000, statistics=True
    )
    rows = pl.scan_parquet(tmp).select(pl.len()).collect().item()
    if rows != len(frame):
        raise OSError(f"{path.name}: wrote {rows} rows, expected {len(frame)}")
    os.replace(tmp, path)
    return path.stat().st_size
