"""Real services: run with `pytest -m live`."""

from __future__ import annotations

import datetime as dt

import interplex as ix
import pytest
from interplex._history import GATEWAY, Api, slug

pytestmark = pytest.mark.live


@pytest.mark.parametrize("asset", ix.ASSETS)
def test_windows_match_the_exchange(tmp_path, asset):
    settings, api = ix.Settings(root=tmp_path), Api(5)
    day = dt.datetime.now(dt.UTC).date() - dt.timedelta(days=2)
    ix.backfill("index", day, day + dt.timedelta(days=1), asset=asset, settings=settings, api=api)
    windows = ix.load_windows(asset, "5m", day, day + dt.timedelta(days=1), settings=settings)
    for row in windows.sample(5, seed=1).iter_rows(named=True):
        market = api.get(f"{GATEWAY}/market/slug/{slug(asset, '5m', row['window'])}", {})["market"]
        terms = market["assetPriceTerms"]
        assert float(terms["priceToBeat"]["value"]) == row["strike"]
        assert float(terms["settlementPrice"]["value"]) == row["settle"]


def test_every_feed_connects(tmp_path):
    settings = ix.Settings(root=tmp_path)
    ix.record(settings, seconds=10)
    now = int(dt.datetime.now(dt.UTC).timestamp()) * 10**9
    for feed in ix.EXCHANGES + ix.PERPETUALS:
        books = ix.load_books(feed, now - 4 * 10**9, now - 2 * 10**9, settings=settings)
        assert (books.age >= 0).all(), feed
        assert (books.price[:, 0, 0] < books.price[:, 1, 0]).all(), feed
