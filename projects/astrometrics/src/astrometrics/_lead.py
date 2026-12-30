"""Which contract to look at on which day."""

from __future__ import annotations

import polars as pl


def lead_contracts(daily: pl.DataFrame) -> pl.DataFrame:
    """Per day, the contract with the highest volume on the previous trading day.

    `daily` holds the 1d bars of one product's outrights (`scan_bars("ohlcv-1d", product=...)`).
    Using the previous day keeps the choice point in time. `roll` marks a change of contract;
    never take a return across it from the joined prices.
    """
    ranked = (
        daily.sort("ts_event", "volume", descending=[False, True])
        .group_by("ts_event", maintain_order=True)
        .agg(pl.col("symbol").first())
        .sort("ts_event")
        .with_columns(symbol=pl.col("symbol").shift(1))
        .drop_nulls()
    )
    return ranked.join(daily, on=["ts_event", "symbol"], how="left").with_columns(
        roll=pl.col("symbol") != pl.col("symbol").shift(1).fill_null(pl.col("symbol"))
    )
