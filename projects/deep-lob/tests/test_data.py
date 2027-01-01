"""Labels, features and normalization: right by hand, and blind to the future."""

from __future__ import annotations

import dataclasses
import datetime as dt

import deep_lob
import numpy as np
import pytest
from deep_lob import (
    DOWN,
    FEATURES,
    FLAT,
    UP,
    build_clock_day,
    classes,
    clock_moves,
    features,
    flat_threshold,
    flatten,
    later_moves,
    load_config,
    load_split,
    normalizer,
    on_clock,
    pooled,
    sampled_rows,
    smoothed_moves,
    spread_out,
    usable,
)
from regenerator import MISSING, Levels


def random_book(n=400, seed=0, depth=10) -> Levels:
    rng = np.random.default_rng(seed)
    bid = 1000 + np.cumsum(rng.integers(-1, 2, n))
    away = np.arange(depth)
    price = np.stack([bid[:, None] - away, bid[:, None] + rng.integers(1, 3, n)[:, None] + away], 1)
    ts = np.cumsum(rng.integers(0, 2_000_000, n))
    return Levels(ts, ts, price.astype(np.int32), rng.integers(1, 50, (n, 2, depth)).astype(np.int32))


def test_moves_by_hand():
    moves = smoothed_moves(np.array([10.0, 11, 13, 12, 16, 20]), 2)
    # t=2: before = (10+11+13)/3, after = (12+16)/2 = 14
    assert moves["past"][2] == pytest.approx(13 - 34 / 3)
    assert moves["clean"][2] == pytest.approx(14 - 13)
    assert moves["paper"][2] == pytest.approx(14 - 34 / 3)
    assert np.isnan(moves["past"]).tolist() == [True, True, False, False, False, False]
    assert np.isnan(moves["clean"]).tolist() == [False, False, False, False, True, True]


def test_moves_match_a_loop():
    mid = np.cumsum(np.random.default_rng(0).integers(-1, 2, 300)) / 2 + 5000
    k, moves = 20, smoothed_moves(np.asarray(mid), 20)
    for t in range(k, 300 - k):
        before, after = mid[t - k : t + 1].mean(), mid[t + 1 : t + k + 1].mean()
        assert moves["paper"][t] == pytest.approx(after - before, abs=1e-9)
        assert moves["clean"][t] == pytest.approx(after - mid[t], abs=1e-9)


def test_clock_moves_match_a_loop():
    rng = np.random.default_rng(0)
    mid, ts = 5000 + np.cumsum(rng.integers(-1, 2, 200)) / 2, np.cumsum(rng.integers(0, 4, 200))  # ns, with ties
    rows, span = np.arange(200), 25
    moves = clock_moves(mid, ts, rows, span * 1e-9)
    known = lambda s: mid[np.flatnonzero(ts <= s)[-1]]  # noqa: E731
    for t in rows:
        back, ahead = ts[t] - span >= ts[0], ts[t] + span <= ts[-1]
        before = np.mean([known(s) for s in range(ts[t] - span, ts[t])]) if back else np.nan
        after = np.mean([known(s) for s in range(ts[t], ts[t] + span)]) if ahead else np.nan
        assert moves["past"][t] == pytest.approx(mid[t] - before, abs=1e-9, nan_ok=True)
        assert moves["clean"][t] == pytest.approx(after - mid[t], abs=1e-9, nan_ok=True)
        assert moves["paper"][t] == pytest.approx(after - before, abs=1e-9, nan_ok=True)


def test_classes():
    moves = np.array([-3.0, -1, 0, 0.5, 1, 2, np.nan])
    assert classes(moves, 1.0).tolist() == [DOWN, FLAT, FLAT, FLAT, FLAT, UP, -1]
    spread = np.random.default_rng(1).normal(size=30_000)
    share = np.bincount(classes(spread, flat_threshold(spread))) / len(spread)
    np.testing.assert_allclose(share, 1 / 3, atol=0.01)


def test_later_moves_start_after_the_delay():
    mid, ts = np.array([1.0, 2, 4, 8, 16]), np.array([0, 10, 20, 30, 40])
    rows = np.array([0, 1, 3])
    assert later_moves(mid, ts, rows, 2, 0).tolist()[:2] == [3, 6]
    assert later_moves(mid, ts, rows, 2, 10).tolist()[:2] == [2, 4]  # starts one state later
    assert later_moves(mid, ts, rows, 2, 35).tolist()[:2] == [0, 0]  # the delay outlasts the horizon
    assert np.isnan(later_moves(mid, ts, rows, 2, 0)[2])


def test_features_by_hand_and_order_of_inputs():
    price = np.array([[[100, 99], [102, 103]], [[101, 100], [102, 103]], [[101, 100], [102, 103]]], np.int32)
    size = np.array([[[5, 1], [7, 2]], [[4, 5], [7, 2]], [[4, 5], [3, 2]]], np.int32)
    book = Levels(np.arange(3), np.arange(3), price, size)
    f = dict(zip(FEATURES, features(book).T))
    assert f["queue_imbalance"][0] == pytest.approx(-2 / 12)
    assert f["depth_imbalance"][1] == 0
    assert f["spread"].tolist() == [2, 1, 1]
    # A better bid of 4: +4. Then 4 of 7 offered leave: +4. Average touch size 6, 5.5, 3.5.
    np.testing.assert_allclose(f["order_flow"], [0, 4 / 11.5, 8 / 15])
    np.testing.assert_allclose(f["activity"], np.log1p([0, 1000 / 2, 1000 / 3]))  # the mid moved once
    assert flatten(book)[0].tolist() == [102, 7, 100, 5, 103, 2, 99, 1]


def test_the_past_does_not_see_the_future():
    a, b = random_book(seed=1), random_book(seed=2)
    t = 250
    mixed = Levels(*(np.concatenate([x[:t], y[t:]]) for x, y in zip(a, b)))
    np.testing.assert_array_equal(features(a)[:t], features(mixed)[:t])
    mids = [(x.price[:, 0, 0] + x.price[:, 1, 0]) / 2 for x in (a, mixed)]
    past = [smoothed_moves(m, 20)["past"][:t] for m in mids]
    np.testing.assert_array_equal(*past)


def test_unusable_states_are_dropped():
    book = random_book(10)
    book.price[3, 0, 9], book.price[5, 0, 0] = MISSING, book.price[5, 1, 0]
    assert usable(book).ts_recv.tolist() == np.delete(book.ts_recv, [3, 5]).tolist()


def test_sampled_rows_are_unbroken_and_do_not_overlap():
    rows = sampled_rows(1000, 5, 100)
    assert rows[0, 0] == 0 and rows[-1, -1] == 999 and (np.diff(rows, axis=1) == 1).all()
    assert len(np.unique(rows)) == 500
    assert len(sampled_rows(350, 5, 100)) == 3
    with pytest.raises(ValueError, match="fewer than one run"):
        sampled_rows(50, 5, 100)


def test_pooled_statistics_equal_those_of_all_rows():
    rng = np.random.default_rng(0)
    days = [rng.normal(100, 3, (n, 4)) for n in (50, 80)]
    stats = [{"states": len(d), "mean": d.mean(0), "var": d.var(0)} for d in days]
    days[0][:, ::2] += 7  # the first day in terms of today's contract
    mean, dev = pooled(stats, [7.0, 0.0])
    np.testing.assert_allclose(mean, np.concatenate(days).mean(0))
    np.testing.assert_allclose(dev, np.concatenate(days).std(0))


@pytest.fixture
def stored(tmp_path, monkeypatch):
    """Seven made-up sessions of one product, with a roll before the fourth."""
    cfg = load_config(root=tmp_path)
    first = [dt.date(2026, 1, d) for d in range(5, 10)]
    cfg = dataclasses.replace(
        cfg, days={"normalize": first, "train": [dt.date(2026, 1, 12)], "validate": [dt.date(2026, 1, 13)]},
        data=cfg.data | {"run_length": 300, "runs_per_day": 2}, task=cfg.task | {"horizons": [20]},
    )  # fmt: skip
    dtype = [("instrument_id", "<u4")]
    books = {}

    def messages(product, day):
        return np.full(3, 1 if day < dt.date(2026, 1, 8) else 2, dtype)

    def levels(m, tick, depth, start, end):
        shift = 0 if m["instrument_id"][0] == 1 else 40
        book = books.setdefault(start, random_book(1000, seed=start % 97))
        return book._replace(price=book.price + shift)

    import polars as pl

    mod = deep_lob._dataset
    monkeypatch.setattr(mod, "load_mbo_array", messages)
    monkeypatch.setattr(mod, "book_levels", levels)
    monkeypatch.setattr(mod, "load_definitions", lambda p, d: pl.DataFrame(
        {"instrument_id": [1, 2], "min_price_increment": [250_000_000] * 2}))  # fmt: skip
    monkeypatch.setattr(mod, "roll_gap", lambda p, d, old, new: 10.0)  # 40 ticks of 0.25
    for day in cfg.sessions:
        mod.build_day(cfg, "XX", day)
    return cfg, books


def test_normalizer_uses_earlier_sessions_in_todays_contract(stored):
    cfg, books = stored
    day = cfg.days["validate"][0]
    earlier = [flatten(b) for b in list(books.values())[1:6]]
    for x in earlier:
        x[:, ::2] += 40
    mean, dev = normalizer(cfg, "XX", day)
    np.testing.assert_allclose(mean, np.concatenate(earlier).mean(0))
    np.testing.assert_allclose(dev, np.concatenate(earlier).std(0))
    with pytest.raises(ValueError, match="earlier sessions"):
        normalizer(cfg, "XX", cfg.days["normalize"][0])


def test_split_windows_stay_inside_their_run(stored):
    cfg, _ = stored
    split = load_split(cfg, ["XX"], cfg.days["validate"], "paper", 20, cfg.days["train"])
    assert split.x.shape == (600, 40) and split.x.dtype == np.float32
    assert (split.ends % 300 >= 99).all() and (split.y[split.ends] >= 0).all()
    assert split.ends.max() == 599 - 20  # the last 20 states have no label
    assert len(spread_out(split, 50)) == 50
    relative = load_split(cfg, ["XX"], cfg.days["validate"], "paper", 20, cfg.days["train"], True)
    np.testing.assert_allclose(relative.x[:, 0], -relative.x[:, 2])  # best offer and bid around the mid


def test_split_without_inputs_and_on_the_clock(stored):
    cfg, _ = stored
    days = cfg.days["validate"]
    full = load_split(cfg, ["XX"], days, "paper", 20, cfg.days["train"])
    light = load_split(cfg, ["XX"], days, "paper", 20, cfg.days["train"], inputs=False)
    assert light.x.shape == (600, 0)
    for name in ("y", "past", "features", "group", "ends"):
        np.testing.assert_array_equal(getattr(light, name), getattr(full, name))
    for day in (*cfg.days["train"], *days):
        build_clock_day(cfg, "XX", day)
    clock = load_split(on_clock(cfg), ["XX"], days, "clean", "0.1s", cfg.days["train"], inputs=False)
    np.testing.assert_array_equal(clock.features, full.features)  # the same rows
    assert len(clock.ends) and np.isfinite(clock.past[clock.ends]).all()
