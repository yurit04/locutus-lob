"""History downloads and readers against a fake API."""

from __future__ import annotations

import datetime as dt

import httpx
import interplex as ix
import polars as pl
import pytest
from interplex._config import NS, polymarket_key
from interplex._history import Api, _iso_ns, slug
from interplex._store import BusyError, day_ns, lock

DAY = dt.date(2026, 12, 1)
T0 = day_ns(DAY) // NS


def average(ts: int) -> float:
    return 50_000 + (ts * 7919 % 1000) / 10


class FakeApi:
    """The index, minute quotes and Kalshi trades; fails once before every third answer."""

    def __init__(self):
        self.calls = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        if self.calls % 3 == 0:
            return httpx.Response(429 if self.calls % 2 else 503)
        q = request.url.params
        if request.url.path.endswith("/asset-prices/history"):
            stamps = range(int(q["from"]), int(q["to"]) + 1)
            # One second of the day has an incomplete average: the 01:00 strike.
            candles = [
                {
                    "timestamp": t,
                    "close": str(average(t)),
                    "tickCount": 59 if t == T0 + 3599 else 60,
                }
                for t in stamps
            ]
            return httpx.Response(200, json={"series": [{"candles": candles}]})
        if request.url.path.endswith("/price-history"):
            start = int(q["timestamp.startTimestamp"]) + 120
            points = [
                {"timestamp": start + m, "longPrice": 0.52, "shortPrice": 0.49}
                for m in (0, 60, 120, 180, 240, 300)
            ]
            return httpx.Response(200, json={"history": points})
        if request.url.path.endswith("/markets"):
            closes = (dt.datetime.fromtimestamp(T0 + 900 * k, dt.UTC) for k in range(1, 97))
            markets = [
                {"ticker": f"K{c:%H%M}", "close_time": f"{c:%Y-%m-%dT%H:%M:%SZ}"} for c in closes
            ]
            return httpx.Response(200, json={"markets": markets})
        page = int(q.get("cursor", 0))
        trade = {"taker_side": "yes" if page else "no", "created_time": "2026-12-01T00:00:01.5Z",
                 "yes_price_dollars": "0.5", "count_fp": "2"}  # fmt: skip
        return httpx.Response(200, json={"trades": [trade], "cursor": "" if page else "1"})


@pytest.fixture
def settings(tmp_path):
    return ix.Settings(root=tmp_path)


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr("interplex._history.time.sleep", lambda _s: None)
    return Api(1e9, httpx.MockTransport(FakeApi()))


def fill(kind, settings, api, **kwargs):
    return ix.backfill(kind, DAY, DAY + dt.timedelta(days=1), settings=settings, api=api, **kwargs)


def test_windows_use_the_average_one_second_before_each_end(settings, api):
    assert fill("index", settings, api) == [DAY]
    got = ix.load_windows("btc", "5m", DAY, DAY + dt.timedelta(days=1), settings=settings)
    row = got.filter(pl.col("window") == (T0 + 600) * NS).row(0, named=True)
    assert row["strike"] == average(T0 + 599)
    assert row["settle"] == average(T0 + 899)
    assert row["up"] == (row["settle"] >= row["strike"])
    # No window without a complete average at both ends: 00:55 and 01:00 touch the bad second,
    # and 00:00 needs the day before.
    missing = {T0 + 3300, T0 + 3600, T0}
    assert {w // NS for w in got["window"]} == set(range(T0, T0 + 86_400, 300)) - missing


def test_quotes_are_dated_when_they_were_knowable(settings, api):
    fill("quotes", settings, api)
    got = ix.load_quotes("btc", "5m", DAY, DAY + dt.timedelta(days=1), settings=settings)
    assert got.height == 288 * 5  # the point labelled at the close says nothing tradable
    assert (got["ts_known"] - got["ts_label"] == 60 * NS).all()
    assert (got["ts_known"] > got["window"]).all()
    assert got["ask"][0] == 0.52 and got["bid"][0] == pytest.approx(0.51)


def test_kalshi_trades_follow_the_cursor(settings, api):
    fill("kalshi", settings, api)
    got = ix.load_kalshi_trades(DAY, DAY + dt.timedelta(days=1), settings=settings)
    assert got.height == 96 * 2 and set(got["side"]) == {1, -1}
    assert got["ts"][0] == T0 * NS + 1_500_000_000


def test_backfill_skips_stored_days_and_never_stores_today(settings, api):
    fill("index", settings, api)
    assert fill("index", settings, api) == []
    today = dt.datetime.now(dt.UTC).date()
    assert ix.backfill("index", today, settings=settings, api=api) == []
    assert ix.status(settings=settings)["data"].to_list() == ["index/btc"]


def test_errors_are_not_stored_as_empty_days(settings, monkeypatch):
    monkeypatch.setattr("interplex._history.time.sleep", lambda _s: None)
    down = Api(1e9, httpx.MockTransport(lambda _r: httpx.Response(500)))
    with pytest.raises(httpx.HTTPStatusError):
        fill("index", settings, down)
    assert not list(settings.root.rglob("*.parquet"))


def test_slug_and_times():
    assert slug("btc", "5m", (T0 + 300) * NS) == "cpc-btc-updown-5m-2026-12-01-0005z"
    assert _iso_ns("2026-12-01T00:00:00.123456789Z") == T0 * NS + 123_456_789
    assert _iso_ns("2026-12-01T00:00:00Z") == T0 * NS


def test_one_process_per_job(tmp_path):
    with lock(tmp_path, "record"), pytest.raises(BusyError), lock(tmp_path, "record"):
        pass


def test_key_file(tmp_path, monkeypatch):
    for name in ("POLYMARKET_KEY_ID", "POLYMARKET_SECRET_KEY"):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "polymarket.env"
    assert polymarket_key(path) is None
    path.write_text("# comment\nexport POLYMARKET_KEY_ID=a\nPOLYMARKET_SECRET_KEY='b=='\n")
    path.chmod(0o644)
    with pytest.raises(PermissionError):
        polymarket_key(path)
    path.chmod(0o600)
    assert polymarket_key(path) == ("a", "b==")
