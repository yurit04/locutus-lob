"""The study table: every minute quote next to what the index said at that moment."""

from __future__ import annotations

import datetime as dt

import interplex as ix
import numba as nb
import numpy as np
import polars as pl

from ._fair import MEMORY, SPAN, recover_index, variance

NS = 1_000_000_000
VARIANCE_SPANS = {"v5m": 300, "v15m": 900, "v1h": 3600, "v6h": 21_600, "v1d": 86_400}


@nb.njit(cache=True, parallel=True)
def _paths(avg, rows):
    out = np.empty((len(rows), SPAN))
    for k in nb.prange(len(rows)):
        recover_index(avg, rows[k], out[k])
    return out


def _trailing_mean(x: np.ndarray, span: int) -> np.ndarray:
    total = np.cumsum(np.insert(x, 0, 0.0))
    out = np.full(len(x), np.nan)
    out[span - 1 :] = (total[span:] - total[:-span]) / span
    return out


def tradable(quotes: pl.DataFrame) -> pl.DataFrame:
    """Quotes a taker could have hit: both sides present, before the close.

    When one side of the book is empty the exchange's history repeats the other side's price (0.99 and
    0.99), and it has 0 and 0 when there was no book. Neither is an offer.
    """
    both = (pl.col("bid") > 0) & (pl.col("ask") - pl.col("bid") > 0.005)  # the tick is a cent
    return quotes.filter(both & (pl.col("ts_known") < pl.col("close")))


def build(
    asset: str, horizon: str, start: dt.date, end: dt.date, *, delay: int = 5, settings=None
) -> tuple[pl.DataFrame, np.ndarray]:
    """(table, paths): one row per `tradable` quote of the windows in [start, end).

    The index is read `delay` seconds before the quote's `ts_known`. That covers the 1 to 2 s the feed
    needs and the unknown seconds between the quote and the end of its minute, which would otherwise
    let the model see a little further than the quote.

    Columns: window, close, strike, settle, up, minute (1 to 4 in a 5-minute window), left
    (seconds from the index reading to the close stamp), bid, ask, v5m to v1d (variance per second,
    trailing), v_slot (same time of day, mean of the seven days before), v_next (realised variance over
    the rest of the window: a target, never an input). `paths` has the last 60 index values.
    """
    early = start - dt.timedelta(days=9)
    index = ix.load_index(asset, early, end + dt.timedelta(days=1), settings=settings)
    t0 = int(index["ts"][0])
    size = (int(index["ts"][-1]) - t0) // NS + 1
    at = ((index["ts"].to_numpy() - t0) // NS).astype(np.int64)
    avg = np.full(size, np.nan)
    avg[at] = np.where(index["fresh"].to_numpy(), index["avg"].to_numpy(), np.nan)
    hole = np.isnan(avg)
    filled = avg[np.maximum.accumulate(np.where(hole, 0, np.arange(size)))]
    holes = np.cumsum(hole)

    table = (
        ix.load_quotes(asset, horizon, start, end, settings=settings)
        .join(ix.load_windows(asset, horizon, start, end, settings=settings), on="window")
        .pipe(tradable)
        .with_columns(row=(pl.col("ts_known") - t0) // NS - delay)
        .with_columns(
            minute=(pl.col("ts_known") - pl.col("window")) // (60 * NS),
            left=(pl.col("close") - t0) // NS - 1 - pl.col("row"),
        )
    )
    rows = table["row"].to_numpy()
    keep = rows >= max(MEMORY, VARIANCE_SPANS["v1d"])
    keep &= holes[rows] == holes[np.maximum(rows - MEMORY, 0)]
    table, rows = table.filter(keep), rows[keep]

    var = np.nan_to_num(variance(filled))
    columns = {name: _trailing_mean(var, span)[rows] for name, span in VARIANCE_SPANS.items()}
    five = _trailing_mean(var, 300)
    day = 86_400
    past = [np.where(rows - k * day + 300 >= 300, five[np.maximum(rows - k * day + 300, 0)], np.nan)
            for k in range(1, 8)]  # fmt: skip
    columns["v_slot"] = np.nanmean(past, axis=0)
    left = table["left"].to_numpy()
    total = np.cumsum(np.insert(var, 0, 0.0))
    # A 60-second change that ends n seconds from now is made of news after now for n >= 60.
    stop = np.minimum(rows + np.maximum(left, 120), size - 1)
    columns["v_next"] = (total[stop + 1] - total[rows + 60]) / (stop + 1 - rows - 60)
    table = table.with_columns(**{k: pl.Series(v) for k, v in columns.items()}).drop(
        "row", "ts_label"
    )
    return table, _paths(filled, rows)
