"""Against the real API (free requests only): `pytest -m live`, needs DATABENTO_API_KEY."""

from __future__ import annotations

import datetime as dt

import polars as pl
import pytest
from assimilator import NotFreeError, connect
from assimilator._convert import bars_frame

pytestmark = pytest.mark.live
MINUTE = 60_000_000_000


def recent_weekday(client) -> dt.date:
    day = client.available()["ohlcv-1d"][1] - dt.timedelta(days=1)
    while day.weekday() > 4:
        day -= dt.timedelta(days=1)
    return day


def test_minute_bars_are_the_sum_of_second_bars(tmp_path):
    client = connect()
    day = recent_weekday(client)

    def bars(schema):
        args = (schema, "ES.FUT", "parent", day, day + dt.timedelta(days=1))
        store = client.fetch(*args, tmp_path / f"{schema}.dbn.zst", client.count(*args))
        return bars_frame(store, None, client.raw_symbols)

    built = (
        bars("ohlcv-1s")
        .group_by("symbol", "instrument_id", pl.col("ts_event") // MINUTE * MINUTE, maintain_order=True)
        .agg(pl.col("open").first(), pl.col("high").max(), pl.col("low").min(),
             pl.col("close").last(), pl.col("volume").sum())
        .sort("symbol", "ts_event")
    )  # fmt: skip
    theirs = bars("ohlcv-1m")
    assert (theirs["symbol"] != "").all() and len(theirs) > 1000
    assert built.equals(theirs)


def test_out_of_plan_data_is_refused(tmp_path):
    client = connect()
    old = recent_weekday(client) - dt.timedelta(days=182)
    args = ("mbo", "ES.v.0", "continuous", old, old + dt.timedelta(days=1))
    path = tmp_path / "x.dbn.zst"
    with pytest.raises(NotFreeError):
        client.fetch(*args, path, 1)
    assert not path.exists()
