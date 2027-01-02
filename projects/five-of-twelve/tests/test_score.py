from __future__ import annotations

import datetime as dt

import interplex as ix
import numpy as np
import polars as pl
import pytest
from five_of_twelve import Blend, build, fee, same_close, summary, taker

NS = 1_000_000_000


def test_fee_matches_the_schedule():
    assert 100 * fee(0.5) == pytest.approx(1.74, abs=0.005)
    assert 100 * fee(0.95) == pytest.approx(0.33, abs=0.005)


def test_an_uninformed_trader_pays_the_spread_and_the_fee():
    rng = np.random.default_rng(0)
    n = 200_000
    true = rng.uniform(0.1, 0.9, n)
    up, bid, ask = rng.random(n) < true, true - 0.005, true + 0.005
    opinion = np.where(rng.random(n) < 0.5, 1.0, 0.0)  # random, always strong enough to trade
    got = taker(opinion, bid, ask, up, np.arange(n))
    cost = 0.005 + fee(true).mean()
    assert got.trades == n
    assert got.low < -cost < got.high
    assert got.mean < 0


def test_taker_knowing_the_truth_wins_what_it_should():
    got = taker(np.array([0.9, 0.5, 0.1]), np.array([0.5] * 3), np.array([0.51] * 3),
                np.array([True, True, True]), np.arange(3))  # fmt: skip
    assert got.trades == 2  # the middle one has no edge
    assert got.mean == pytest.approx(((1 - 0.51 - fee(0.51)) + (0.5 - 1 - fee(0.5))) / 2)


def test_interval_counts_windows_not_trades():
    profit = np.random.default_rng(1).normal(0, 1, 400)
    alone = summary(profit, np.arange(400))
    repeated = summary(np.repeat(profit, 5), np.repeat(np.arange(400), 5))
    assert repeated.trades == 2000 and repeated.windows == 400
    assert repeated.high - repeated.low == pytest.approx(alone.high - alone.low)


def test_blend_ignores_a_useless_model():
    rng = np.random.default_rng(2)
    true = rng.uniform(0.05, 0.95, 50_000)
    blend = Blend().fit([true, rng.uniform(0.05, 0.95, 50_000)], rng.random(50_000) < true)
    assert blend.weights[1] == pytest.approx(1, abs=0.05)
    assert blend.weights[2] == pytest.approx(0, abs=0.05)


def test_same_close_lock_is_never_lost():
    rng, n = np.random.default_rng(3), 5_000
    settle, close = rng.normal(0, 10, n), np.arange(n) * 300 * NS

    def side(seed):
        r = np.random.default_rng(seed)
        strike, bid = r.normal(0, 10, n), r.uniform(0.02, 0.9, n).round(2)
        return pl.DataFrame({"window": close, "minute": 1, "close": close, "ts_known": close,
                             "strike": strike, "bid": bid, "ask": bid + 0.01, "up": settle >= strike})  # fmt: skip

    got = same_close(side(4), side(5))
    assert got.height == n
    assert (got["profit"] >= got["lock"] - 1e-12).all()


def test_table_reads_the_index_only_up_to_the_delay(tmp_path):
    """Changing the index after the reading time changes outcomes, never the inputs."""
    settings = ix.Settings(root=tmp_path)
    first, day = dt.date(2026, 11, 28), dt.date(2026, 12, 7)
    epoch = dt.date(1970, 1, 1)
    start = (day - epoch).days * 86_400
    x = 50_000 + np.cumsum(np.random.default_rng(6).normal(0, 1, 11 * 86_400))
    window, cut = start + 43_200, start + 43_200 + 115

    def store(values):
        (tmp_path / "index/btc").mkdir(parents=True, exist_ok=True)
        for k in range(11):
            d = first + dt.timedelta(days=k)
            s = (d - epoch).days * 86_400
            part = values[k * 86_400 : (k + 1) * 86_400]
            pl.DataFrame({"ts": (s + np.arange(86_400)) * NS, "avg": part, "fresh": True}).write_parquet(
                tmp_path / f"index/btc/{d}.parquet")  # fmt: skip

    (tmp_path / "quotes/btc-5m").mkdir(parents=True)
    pl.DataFrame({"window": [window * NS], "ts_label": [(window + 60) * NS],
                  "ts_known": [(window + 120) * NS], "bid": [0.4], "ask": [0.41]}).write_parquet(
        tmp_path / f"quotes/btc-5m/{day}.parquet")  # fmt: skip
    store(x)
    a, path_a = build("btc", "5m", day, day + dt.timedelta(days=1), delay=5, settings=settings)
    later = cut - (first - epoch).days * 86_400 + 1
    x[later:] += 1_000
    store(x)
    b, path_b = build("btc", "5m", day, day + dt.timedelta(days=1), delay=5, settings=settings)
    assert a["left"].to_list() == [299 - 115] and a["minute"].to_list() == [2]
    inputs = [c for c in a.columns if c not in ("settle", "up", "v_next")]
    assert a.select(inputs).equals(b.select(inputs))
    assert (path_a == path_b).all()
    assert a["settle"][0] != b["settle"][0]
