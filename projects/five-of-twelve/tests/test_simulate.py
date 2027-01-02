"""The simulator on small hand-made books, and against a slow reference that follows its rules."""

from __future__ import annotations

import interplex as ix
import numpy as np
import polars as pl
import pytest
from five_of_twelve import (
    LookAheadError,
    Market,
    Recording,
    evaluate,
    fee,
    load_recording,
    rest,
    simulate,
    take,
)
from five_of_twelve._simulate import IMMEDIATE

NS = 1_000_000_000
STEP = 300 * NS
T0 = 1_798_848_000 * NS  # 2 January 2027
EVERY = NS  # a coarse grid keeps the examples readable


def recording(price, size, trades=(), up=True, every=EVERY, per_window=300) -> Recording:
    """`price`, `size` (n, 2, depth); `trades` are (seconds from the start, price, size, side)."""
    price, size = np.asarray(price, float), np.asarray(size, float)
    n = len(price)
    ts = T0 + np.arange(n) * every
    window = T0 + np.arange(n) // per_window * STEP
    nothing = np.full(n, np.nan)
    book = ix.Books(ts, np.zeros(n, np.int64), price, size)
    market = Market(ts, window, (window + STEP - ts) / NS, nothing, nothing, book, {}, {})
    tape = pl.DataFrame(
        [(T0 + int(t * NS), p, q, s) for t, p, q, s in trades],
        schema={"ts_recv": pl.Int64, "price": pl.Float64, "size": pl.Float64, "side": pl.Int8},
        orient="row",
    )
    windows = np.unique(window)
    ups = np.broadcast_to(up, windows.shape)
    return Recording(market, tape, pl.DataFrame({"window": windows, "up": ups}))


def flat(n=20, bid=(0.50, 0.49), ask=(0.51, 0.52), size=((10, 20), (10, 20)), **more) -> Recording:
    return recording(np.tile([bid, ask], (n, 1, 1)), np.tile(size, (n, 1, 1)), **more)


def one(rec, order, delay=1.0) -> dict:
    return simulate(rec, lambda market: order, delay=delay).row(0, named=True)


def test_a_taker_gets_the_later_book_up_to_its_limit():
    rec = flat()
    rec.market.book.price[3:, 1] = (
        0.53,
        0.54,
    )  # the offer moves away two seconds after the decision
    assert one(rec, take([1], 1, 0.60, 5), delay=1)["value"] == pytest.approx(5 * 0.51)
    assert one(rec, take([1], 1, 0.60, 5), delay=2)["value"] == pytest.approx(5 * 0.53)
    assert one(rec, take([1], 1, 0.60, 5), delay=1.1)["value"] == pytest.approx(5 * 0.53)
    assert one(rec, take([1], 1, 0.51, 5), delay=2)["filled"] == 0


def test_a_taker_walks_displayed_size_and_cannot_take_it_twice():
    rec = flat()
    got = one(rec, take([1], 1, 0.52, 100))
    assert got["filled"] == 30 and got["value"] == pytest.approx(10 * 0.51 + 20 * 0.52)
    assert got["fee_base"] == pytest.approx(10 * 0.51 * 0.49 + 20 * 0.52 * 0.48)
    both = simulate(rec, lambda m: take([1, 5], 1, 0.51, 8))
    assert both["filled"].to_list() == [8, 2]
    down = one(rec, take([1], -1, 0.49, 15))  # buying Down is selling Up at the bid
    assert down["value"] == pytest.approx(10 * 0.50 + 5 * 0.49)
    assert down["gross"] == pytest.approx(down["value"] - 15)  # Up won


def test_a_resting_order_waits_for_the_queue():
    sells = [(3.5, 0.50, 6, -1), (4.5, 0.50, 6, -1), (5.5, 0.50, 1, 1), (6.5, 0.50, 1, -1)]
    rec = flat(trades=sells)
    got = one(rec, rest([1], 1, 0.50, 5, 15))  # ten contracts are ahead
    assert got["filled"] == 3  # 2 of the second sale, 1 of the last; the purchase does not count
    assert got["value"] == pytest.approx(1.5) and got["fee_base"] == 0
    early = flat(trades=[(1.5, 0.50, 100, -1)])  # before the order arrived
    assert one(early, rest([1], 1, 0.50, 5, 15))["filled"] == 0
    inside = flat(ask=(0.52, 0.53), trades=[(3.5, 0.51, 2, -1)])  # a new best price has no queue
    assert one(inside, rest([1], 1, 0.51, 5, 15))["filled"] == 2


def test_a_market_that_moves_through_fills_everything():
    rec = flat()
    rec.market.book.price[6:] = [[0.47, 0.46], [0.48, 0.49]]
    assert one(rec, rest([1], 1, 0.50, 5, 15))["filled"] == 5
    assert one(rec, rest([1], -1, 0.51, 5, 15))["filled"] == 0
    through = flat(trades=[(3.5, 0.49, 2, -1)])  # traded below our bid: we were first
    assert one(through, rest([1], 1, 0.50, 5, 15))["filled"] == 2


def test_cancelling_takes_the_delay_too():
    rec = flat(trades=[(5.5, 0.50, 50, -1)])
    assert one(rec, rest([1], 1, 0.50, 5, 4), delay=1)["filled"] == 0
    assert one(rec, rest([1], 1, 0.50, 5, 4), delay=2)["filled"] == 5


def test_orders_refused_on_arrival():
    sold = [(5.5, 0.40, 500, -1)]
    assert one(flat(trades=sold), rest([1], 1, 0.51, 5, 15))["filled"] == 0  # would have traded
    assert one(flat(trades=sold), rest([1], 1, 0.45, 5, 15))["filled"] == 0  # queue out of sight
    assert one(flat(trades=sold), rest([1], 1, 0.49, 5, 15))["filled"] == 5


def test_orders_end_with_their_window():
    rec = flat(40, trades=[(25, 0.50, 500, -1)], per_window=20)
    assert one(rec, rest([1], 1, 0.50, 5, 39))["filled"] == 0
    assert one(rec, take([19], 1, 0.60, 5))["filled"] == 0  # arrives after the close


def test_one_trade_fills_our_orders_once():
    rec = flat(ask=(0.53, 0.54), trades=[(5.5, 0.51, 6, -1)])
    got = simulate(rec, lambda m: rest([1, 2], 1, [0.51, 0.52], 5, 15))
    assert got["filled"].to_list() == [1, 5]  # the better price first


def test_looking_ahead_is_refused():
    rng = np.random.default_rng(0)
    bid = 0.5 + np.round(rng.integers(-3, 4, 300) / 100, 2)
    price = np.stack([np.stack([bid, bid - 0.01], 1), np.stack([bid + 0.01, bid + 0.02], 1)], 1)
    rec = recording(price, np.full((300, 2, 2), 10.0))

    def honest(market):
        b = market.book.price[:, 0, 0]
        return take(np.flatnonzero(b[1:] > b[:-1]) + 1, 1, 0.60, 1)

    def peeking(market):
        b = market.book.price[:, 0, 0]
        return take(np.flatnonzero(b[1:] > b[:-1]), 1, 0.60, 1)

    def centred(market):
        b = market.book.price[:, 0, 0]
        return take(np.arange(len(b)), 1, 0.60, b / b.mean())  # sized by the whole day's mean

    assert simulate(rec, honest).height > 50
    for cheat in (peeking, centred):
        with pytest.raises(LookAheadError):
            simulate(rec, cheat)


@pytest.mark.parametrize(
    "order, message",
    [
        (take([99], 1, 0.5, 1), "row"),
        (take([1], 0, 0.5, 1), "side"),
        (take([1], 1, 0.505, 1), "price"),
        (take([1], 1, 1.0, 1), "price"),
        (take([1], 1, 0.5, 0), "size"),
        (take([1], 1, np.nan, 1), "price"),
        (rest([5], 1, 0.5, 1, 5), "until"),
    ],
)
def test_impossible_orders_are_refused(order, message):
    with pytest.raises(ValueError, match=message):
        simulate(flat(), lambda market: order)


def martingale(windows, seed, start=50, rows=60):
    """Fair prices: each window's mid is a true probability that moves and then pays 0 or 1."""
    rng = np.random.default_rng(seed)
    mid = np.empty((windows, rows))
    mid[:, 0] = start
    for k in range(1, rows):  # a fair walk in cents, stopped near the edges
        move = rng.integers(0, 2, windows) * 2 - 1
        mid[:, k] = mid[:, k - 1] + move * ((mid[:, k - 1] > 5) & (mid[:, k - 1] < 95))
    up = rng.random(windows) < mid[:, -1] / 100
    c = mid.ravel()
    price = np.stack([np.stack([c - 1, c - 2], 1), np.stack([c + 1, c + 2], 1)], 1) / 100
    return recording(price, np.full((len(c), 2, 2), 1e6), up=up, per_window=rows), rng


def test_a_random_taker_loses_the_spread_and_the_fee():
    rec, rng = martingale(20_000, 1)
    rows = np.arange(20_000) * 60 + 30
    orders = take(rows, rng.choice([-1, 1], len(rows)), 0.50, 10)
    orders = orders.with_columns(price=pl.when(pl.col("side") > 0).then(0.99).otherwise(0.01))
    got = simulate(rec, lambda m: orders.filter(pl.col("row") < len(m.ts)))
    paid = (got["value"] / got["filled"]).to_numpy()
    result = evaluate(got)
    assert got["filled"].min() == 10
    assert result.low < -(0.01 + fee(paid).mean()) < result.high
    assert evaluate(got, 0.11).mean < result.mean < 0


def test_a_random_quoter_is_filled_when_it_hurts():
    """With nobody but the moving price to trade with, a resting bid is only ever run over."""
    rec, _ = martingale(20_000, 2, start=15)
    rows = np.arange(20_000) * 60 + 5
    bid = rec.market.book.price[rows, 0, 0]
    orders = rest(rows, 1, bid, 10, rows + 50)
    got = simulate(rec, lambda m: orders.filter(pl.col("row") < len(m.ts)))
    result = evaluate(got)
    assert 0.5 < (got["filled"] > 0).mean() < 1
    assert result.low < -0.01 < result.high < 0  # the bid is a cent too high by then


def reference(rec, orders, lag):
    """The rules of `_simulate`, order by order in dictionaries."""
    m, cents = rec.market, lambda x: round(x * 100)
    n = len(m.ts)
    book = [
        [{cents(p): q for p, q in zip(m.book.price[j, s], m.book.size[j, s]) if p == p}
         for s in (0, 1)] for j in range(n)
    ]  # fmt: skip
    out = [dict(o, filled=0.0, value=0.0, base=0.0, state="new") for o in orders]
    taken, depth = {}, m.book.price.shape[2]
    for j in range(n):
        before = m.ts[j - 1] if j else -1
        for t in rec.trades.filter(pl.col("ts_recv") > before, pl.col("ts_recv") <= m.ts[j]).rows():
            _, p, q, taker = t
            p = cents(p)
            hit = [o for o in out if o["state"] == "live" and o["side"] == -taker]
            first = [o for o in hit if (cents(o["price"]) - p) * o["side"] > 0]
            for o in first + [o for o in hit if cents(o["price"]) == p]:
                if q <= 0 or o["filled"] >= o["size"]:
                    continue
                wait = 0 if o in first else o["ahead"]
                got = min(o["size"] - o["filled"], max(q - wait, 0))
                o["ahead"] = max(o["ahead"] - q, 0) if o not in first else o["ahead"]
                o["filled"] += got
                o["value"] += got * o["price"]
                q -= got
        if j and m.window[j] != m.window[j - 1]:
            taken = {}
            for o in out:
                if o["state"] == "live":
                    o["state"] = "done"
        bids, asks = book[j]
        for o in out:
            limit, other = cents(o["price"]), asks if o["side"] > 0 else bids
            if o["state"] == "live":
                if any((p - limit) * o["side"] <= 0 for p in other):
                    o["value"] += (o["size"] - o["filled"]) * o["price"]
                    o["filled"] = o["size"]
                if o["filled"] >= o["size"] or o["until"] + lag <= j:
                    o["state"] = "done"
        for o in out:
            if o["state"] != "new" or o["row"] + lag != j:
                continue
            o["state"] = "done"
            if m.window[o["row"]] != m.window[j]:
                continue
            limit = cents(o["price"])
            other, mine = (asks, bids) if o["side"] > 0 else (bids, asks)
            good = sorted(
                (p for p in other if (p - limit) * o["side"] <= 0), key=lambda p: p * o["side"]
            )
            if o["until"] == IMMEDIATE:
                for p in good:
                    got = min(
                        o["size"] - o["filled"], max(other[p] - taken.get((o["side"], p), 0), 0)
                    )
                    taken[o["side"], p] = taken.get((o["side"], p), 0) + got
                    o["filled"] += got
                    o["value"] += got * p / 100
                    o["base"] += got * p / 100 * (1 - p / 100)
            elif not good and (other or mine):
                hidden = len(mine) == depth and all((p - limit) * o["side"] > 0 for p in mine)
                if not hidden:
                    o["state"], o["ahead"] = "live", mine.get(limit, 0.0)
    return [[o[k] for o in out] for k in ("filled", "value", "base")]


@pytest.mark.parametrize("seed", range(6))
def test_engine_matches_the_reference(seed):
    rng = np.random.default_rng(seed)
    n, depth = 400, 3
    mid = np.clip(50 + np.cumsum(rng.integers(-1, 2, n)), 8, 92)
    price, size = np.full((n, 2, depth), np.nan), np.zeros((n, 2, depth))
    for j in range(n):
        for s in (0, 1):
            k = depth if rng.random() < 0.9 else int(rng.integers(0, depth))  # thin or empty sides
            away = np.sort(rng.choice(np.arange(1, 6), k, replace=False))
            price[j, s, :k] = (mid[j] + (away if s else -away)) / 100
            size[j, s, :k] = rng.integers(1, 30, k)
    when = np.sort(rng.uniform(0, n, 600))
    trades = [(t, (mid[int(t)] + rng.integers(-3, 4)) / 100, float(rng.integers(1, 40)),
               int(rng.choice([-1, 1]))) for t in when]  # fmt: skip
    rec = recording(price, size, trades, per_window=100, up=rng.random(4) < 0.5)
    rows = np.sort(rng.integers(0, n, 150))
    side = rng.choice([-1, 1], 150)
    limit = (mid[rows] + rng.integers(-4, 5, 150)) / 100
    want = rng.integers(1, 40, 150).astype(float)
    until = np.where(rng.random(150) < 0.3, IMMEDIATE, rows + rng.integers(1, 40, 150))
    orders = pl.DataFrame({"row": rows, "side": side, "price": limit, "size": want, "until": until})
    got = simulate(rec, lambda m: orders.filter(pl.col("row") < len(m.ts)), delay=2)
    filled, value, base = reference(rec, orders.to_dicts(), 2)
    np.testing.assert_allclose(got["filled"], filled)
    np.testing.assert_allclose(got["value"], value)
    np.testing.assert_allclose(got["fee_base"], base, atol=1e-12)
    resting = got["until"] != IMMEDIATE
    assert got.filter(resting)["filled"].sum() > 100 and got.filter(~resting)["filled"].sum() > 100


def test_a_recording_shows_nothing_early_and_drops_windows_with_holes(monkeypatch):
    start, end, every = T0, T0 + 3 * STEP, 100_000_000
    seconds = np.arange(-120, 901)
    index = pl.DataFrame({"ts": T0 + seconds * NS, "avg": 1000.0 + seconds, "fresh": True})
    monkeypatch.setattr(ix, "load_index", lambda a, s, e, settings=None: index.filter(
        pl.col("ts").is_between(s, e, closed="left")))  # fmt: skip
    monkeypatch.setattr(ix, "load_windows", lambda *a, settings=None: pl.DataFrame(
        {"window": [T0 + k * STEP for k in range(3)], "up": [True, False, True]}))  # fmt: skip
    trade = {"ts_recv": [T0 + 50_000_000, T0 + 100_000_000, T0 + 150_000_000], "ts": [T0] * 3,
             "price": [0.5] * 3, "size": [1.0, 2.0, 4.0], "side": [1, -1, 1],
             "window": [T0, T0, T0 - STEP]}  # fmt: skip
    monkeypatch.setattr(ix, "load_trades", lambda *a, settings=None: pl.DataFrame(trade))

    def books(feed, s, e, *, every, depth, settings=None):
        ts = np.arange(s, e, every)
        age = np.zeros(len(ts), np.int64)
        age[ts < s + NS] = -1  # slow first book: fine
        age[(ts >= s + STEP + 60 * NS) & (ts < s + STEP + 61 * NS)] = -1  # a hole in the second
        full = np.ones((len(ts), 2, depth))
        return ix.Books(ts, age, full * 0.5, full)

    monkeypatch.setattr(ix, "load_books", books)
    rec = load_recording(start, end, feeds=("coinbase",), every=every, depth=2)
    m = rec.market
    row = lambda s: int(s * NS // every)  # noqa: E731
    assert m.avg[row(10)] == 1008 and m.avg[row(10) - 1] == 1007  # two seconds late
    assert np.isnan(m.strike[row(0.9)]) and m.strike[row(1)] == 999
    assert np.isnan(m.strike[row(300.9)]) and m.strike[row(301)] == 1299
    assert m.left[0] == 300 and m.left[row(299)] == 1
    assert m.flow["coinbase"][:3].tolist() == [[0, 0], [1, 2], [4, 0]]
    assert rec.outcomes["window"].to_list() == [T0, T0 + 2 * STEP]
    assert rec.trades["size"].to_list() == [1, 2]  # the third names a window that had closed
    with pytest.raises(ValueError, match="boundaries"):
        load_recording(start + NS, end)
