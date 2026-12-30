"""Our replay against Databento's own top of book. Needs an API key: `pytest -m live`."""

from __future__ import annotations

import datetime as dt

import numpy as np
import polars as pl
import pytest
from assimilator import connect
from astrometrics import top_of_book

UTC = dt.UTC


@pytest.mark.live
def test_touch_matches_databento_mbp1(tmp_path):
    client = connect()
    day = client.available()["mbo"][1] - dt.timedelta(days=1)
    while day.weekday() > 4:
        day -= dt.timedelta(days=1)

    def fetch(schema, start, end):
        args = (schema, "ES.v.0", "continuous", start, end)
        path = tmp_path / f"{schema}.dbn.zst"
        return client.fetch(*args, path, client.count(*args)).to_ndarray()

    noon = dt.datetime(day.year, day.month, day.day, 12, tzinfo=UTC)
    # From midnight, where the snapshot is, to the end of the compared hour.
    midnight = noon.replace(hour=0)
    ours = top_of_book(fetch("mbo", midnight, noon + dt.timedelta(hours=1)), 250_000_000)
    theirs = fetch("mbp-1", noon, noon + dt.timedelta(hours=1))
    theirs = theirs[(theirs["flags"] & 128) > 0]
    names = {"bid_px": "bid_px_00", "bid_sz": "bid_sz_00", "bid_ct": "bid_ct_00",
             "ask_px": "ask_px_00", "ask_sz": "ask_sz_00", "ask_ct": "ask_ct_00"}  # fmt: skip
    expected = pl.DataFrame(
        {"ts_recv": theirs["ts_recv"].astype(np.int64)}
        | {k: theirs[v].astype(np.int64) for k, v in names.items()}
    ).unique("ts_recv", keep="last", maintain_order=True)
    got = expected.select("ts_recv").join_asof(
        ours.unique("ts_recv", keep="last", maintain_order=True), on="ts_recv"
    )
    same = pl.Series([True] * len(expected))
    for k in names:
        same &= expected[k] == got[k]
    print(f"{same.mean():.6%} of {len(expected)} states agree")
    assert len(expected) > 1000 and same.mean() > 0.9999
