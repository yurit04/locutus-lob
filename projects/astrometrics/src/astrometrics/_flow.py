"""Order-flow measures on the receive clock: a value at time t uses only rows with ts_recv <= t."""

from __future__ import annotations

import numpy as np
import polars as pl


def _change(price: str, size: str, sign: int) -> pl.Expr:
    """One side's flow: size joining minus size leaving the best price (Cont et al., 2014)."""
    px, was = pl.col(price) * sign, pl.col(price).shift(1) * sign
    joined = pl.when(px >= was).then(pl.col(size)).otherwise(0)
    left = pl.when(px <= was).then(pl.col(size).shift(1)).otherwise(0)
    return joined - left


def order_flow_imbalance(touch: pl.DataFrame) -> pl.DataFrame:
    """Adds `ofi`: contracts of net buying pressure added by each change of the touch.

    Expects the rows of `top_of_book`; those with an empty side or a crossed book are dropped.
    """
    return (
        touch.filter(pl.col("bid_px") < pl.col("ask_px"))  # drops nulls as well
        .with_columns(ofi=_change("bid_px", "bid_sz", 1) - _change("ask_px", "ask_sz", -1))
        .with_columns(pl.col("ofi").fill_null(0))
    )


def sample(touch: pl.DataFrame, start: int, end: int, step: int) -> pl.DataFrame:
    """State of the touch at start, start + step, ... (< end), as known at each time.

    `mid` is in units of 1e-9, `imbalance` is (bid - ask) / (bid + ask) size at the touch,
    `flow` the order-flow imbalance over the `step` ns up to the time.
    """
    book = order_flow_imbalance(touch).with_columns(
        cum=pl.col("ofi").cum_sum(),
        mid=(pl.col("bid_px") + pl.col("ask_px")) / 2,
        imbalance=(pl.col("bid_sz").cast(pl.Float64) - pl.col("ask_sz"))
        / (pl.col("bid_sz") + pl.col("ask_sz")),
    )
    grid = pl.DataFrame({"ts": np.arange(start - step, end, step, dtype=np.int64)})
    return (
        grid.join_asof(book.drop("ts_event", "ofi"), left_on="ts", right_on="ts_recv")
        .with_columns(flow=pl.col("cum").diff())
        .drop("cum")
        .slice(1)
    )


def forward_change(steps: int, tick: int, delay: int = 0) -> pl.Expr:
    """Mid change in ticks over `steps` samples, starting `delay` samples after now.

    The outcome to predict, never an input. `delay` models latency: the price move that
    happens before an order based on this sample could arrive is not counted.
    """
    mid = pl.col("mid")
    return (mid.shift(-steps - delay) - mid.shift(-delay)) / tick


def order_lifetimes(messages: pl.DataFrame) -> pl.DataFrame:
    """Orders added and gone within the day: size, lifetime (exchange clock) and if they traded.

    Takes `assimilator.load_mbo`. Snapshot orders are left out, since their entry time is not
    an arrival in this day's flow; orders still resting at the end are left out as well.
    """
    added = messages.filter(pl.col("action") == "A", pl.col("flags") & 32 == 0).select(
        "order_id", "side", "size", added="ts_event"
    )
    gone = (
        messages.filter(pl.col("action") == "C")
        .group_by("order_id")
        .agg(removed=pl.col("ts_event").max(), cancelled=pl.col("size").sum())
    )
    filled = messages.filter(pl.col("action") == "F").select("order_id").unique()
    resting = messages.filter(pl.col("action").is_in(["A", "M"])).group_by("order_id").agg(
        final_size=pl.col("size").last()
    )  # fmt: skip
    return (
        added.unique("order_id", keep="first")
        .join(gone, on="order_id")
        .join(resting, on="order_id")
        .filter(pl.col("cancelled") >= pl.col("final_size"))
        .join(filled.with_columns(traded=pl.lit(True)), on="order_id", how="left")
        .select(
            "order_id", "side", "size",
            lifetime_ns=pl.col("removed") - pl.col("added"),
            traded=pl.col("traded").fill_null(False),
        )
    )  # fmt: skip
