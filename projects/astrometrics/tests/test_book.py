from __future__ import annotations

import numpy as np
import polars as pl
import pytest
from astrometrics import (
    forward_change,
    lead_contracts,
    order_flow_imbalance,
    order_lifetimes,
    sample,
    top_of_book,
    top_of_book_reference,
)
from polars.testing import assert_frame_equal

TICK = 250_000_000
DTYPE = [("ts_event", "<u8"), ("order_id", "<u8"), ("price", "<i8"), ("size", "<u4"),
         ("flags", "u1"), ("action", "S1"), ("side", "S1"), ("ts_recv", "<u8")]  # fmt: skip


def random_messages(seed: int, n: int = 3000) -> np.ndarray:
    """Adds, partial and full cancels, modifies, trades, unknown ids, multi-message events."""
    rng = np.random.default_rng(seed)
    out, live = [], {}
    for i in range(n):
        kind, side = rng.random(), rng.choice([b"A", b"B"])
        price = int(4000 + rng.integers(-8, 9)) * TICK
        size, flags = int(rng.integers(1, 9)), 128 if rng.random() < 0.7 else 0
        if i == 0 or kind < 0.002:
            out.append((i, 0, np.iinfo(np.int64).max, 0, flags, b"R", b"N", i))
            live.clear()
        elif kind < 0.42 or not live:
            live[i] = side
            out.append((i, i, price, size, flags, b"A", side, i))
        elif kind < 0.75:
            oid = int(rng.choice(list(live)))
            out.append((i, oid, price, size, flags, b"C", live[oid], i))
        elif kind < 0.92:
            oid = int(rng.choice(list(live)))
            out.append((i, oid, price, size, flags, b"M", live[oid], i))
        elif kind < 0.95:
            out.append((i, 10**9 + i, price, size, flags, b"C", side, i))
        else:
            out.append((i, 0, price, size, flags, rng.choice([b"T", b"F", b"N"]), side, i))
    return np.array(out, DTYPE)


@pytest.mark.parametrize("seed", range(8))
def test_replay_matches_the_reference(seed):
    m = random_messages(seed)
    fast, slow = top_of_book(m, TICK), top_of_book_reference(m, TICK)
    assert len(fast) > 100 and fast.null_count()["bid_px"][0] > 0
    assert_frame_equal(fast, slow)


def test_prices_off_the_tick_are_refused():
    m = random_messages(0)
    with pytest.raises(ValueError, match="multiples"):
        top_of_book(m, TICK * 3)


def touch(rows) -> pl.DataFrame:
    names = ("ts_recv", "ts_event", "bid_px", "bid_sz", "bid_ct", "ask_px", "ask_sz", "ask_ct")
    return pl.DataFrame(rows, schema=dict.fromkeys(names, pl.Int64), orient="row")


BOOK = touch(
    [
        (10, 9, 100, 5, 1, 102, 7, 1),
        (20, 19, 100, 8, 2, 102, 7, 1),  # 3 join the bid: +3
        (30, 29, 100, 8, 2, 101, 4, 1),  # 4 offered at a better price: -4
        (40, 39, 100, 8, 2, 102, 7, 1),  # those 4 leave the offer: +4
        (50, 49, 99, 6, 1, 102, 7, 1),  # the bid of 8 is gone: -8
        (60, 59, None, 0, 0, 102, 7, 1),  # one side empty: dropped
    ]
)


def test_order_flow_imbalance_by_hand():
    assert order_flow_imbalance(BOOK)["ofi"].to_list() == [0, 3, -4, 4, -8]


def test_sample_uses_only_the_past():
    s = sample(BOOK, 20, 60, 15)
    assert s["ts"].to_list() == [20, 35, 50]
    assert s["mid"].to_list() == [101.0, 100.5, 100.5]
    assert s["flow"].to_list() == [None, -4, -4]  # nothing known at t=5; (20,35]; (35,50]
    # Changing the future must not change the past.
    cut = sample(BOOK.filter(pl.col("ts_recv") <= 35), 20, 60, 15)
    assert_frame_equal(s.head(2), cut.head(2))


def test_lead_contract_is_yesterdays_most_traded():
    daily = pl.DataFrame(
        {
            "ts_event": [1, 1, 2, 2, 3, 3],
            "symbol": ["ESZ6", "ESH7"] * 3,
            "volume": [100, 10, 20, 90, 5, 99],
            "close": [1.0, 2.0, 1.1, 2.1, 1.2, 2.2],
        }
    )
    lead = lead_contracts(daily)
    assert lead.select("ts_event", "symbol", "roll").rows() == [(2, "ESZ6", False), (3, "ESH7", True)]


def test_order_lifetimes():
    rows = [
        ("A", 1, 5, 0, 10), ("A", 2, 3, 0, 20), ("A", 3, 1, 32, 5), ("A", 4, 2, 0, 25),
        ("C", 1, 2, 0, 30), ("C", 1, 3, 0, 70), ("F", 2, 3, 0, 40), ("C", 2, 3, 0, 40),
        ("C", 3, 1, 0, 50), ("C", 4, 1, 0, 60),
    ]  # fmt: skip
    m = pl.DataFrame(rows, schema=["action", "order_id", "size", "flags", "ts_event"], orient="row")
    out = order_lifetimes(m.with_columns(side=pl.lit("B"))).sort("order_id")
    # 3 came from the snapshot, 4 still rests
    assert out.select("order_id", "lifetime_ns", "traded").rows() == [(1, 60, False), (2, 20, True)]


def test_forward_change_starts_after_the_delay():
    s = pl.DataFrame({"mid": [0.0, 10.0, 30.0, 60.0]})
    assert s.select(forward_change(1, 10)).to_series().to_list() == [1, 2, 3, None]
    assert s.select(forward_change(1, 10, delay=1)).to_series().to_list() == [2, 3, None, None]
