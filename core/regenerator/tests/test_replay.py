"""The fast replays against the slow reference, on random messages."""

from __future__ import annotations

import numpy as np
import pytest
from polars.testing import assert_frame_equal
from regenerator import (
    MISSING,
    book_levels,
    book_levels_reference,
    top_of_book,
    top_of_book_reference,
)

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
def test_touch_matches_the_reference(seed):
    m = random_messages(seed)
    fast, slow = top_of_book(m, TICK), top_of_book_reference(m, TICK)
    assert len(fast) > 100 and fast.null_count()["bid_px"][0] > 0
    assert_frame_equal(fast, slow)


def test_prices_off_the_tick_are_refused():
    m = random_messages(0)
    with pytest.raises(ValueError, match="multiples"):
        top_of_book(m, TICK * 3)
    with pytest.raises(ValueError, match="multiples"):
        book_levels(m, TICK * 3)


def assert_levels_equal(a, b):
    for name, x, y in zip(a._fields, a, b):
        np.testing.assert_array_equal(x, y, err_msg=name)


@pytest.mark.parametrize("depth", [1, 3, 10])
@pytest.mark.parametrize("seed", range(4))
def test_levels_match_the_reference(seed, depth):
    m = random_messages(seed)
    fast = book_levels(m, TICK, depth)
    assert len(fast.ts_recv) > 100 and (fast.price == MISSING).any()
    assert_levels_equal(fast, book_levels_reference(m, TICK, depth))
    window = (500, 2000)
    assert_levels_equal(
        book_levels(m, TICK, depth, *window), book_levels_reference(m, TICK, depth, *window)
    )


def test_first_level_is_the_touch():
    m = random_messages(1)
    levels = book_levels(m, TICK, 10)
    touch = top_of_book(m, TICK)
    at = np.searchsorted(touch["ts_recv"].to_numpy(), levels.ts_recv, side="right") - 1
    for s, side in enumerate(("bid", "ask")):
        px = touch[f"{side}_px"].fill_null(int(MISSING) * TICK).to_numpy()[at]
        np.testing.assert_array_equal(levels.price[:, s, 0], px // TICK)
        np.testing.assert_array_equal(levels.size[:, s, 0], touch[f"{side}_sz"].to_numpy()[at])


def test_later_messages_do_not_change_earlier_states():
    m = random_messages(2)
    whole, cut = book_levels(m, TICK), book_levels(m[:1500], TICK)
    n = len(cut.ts_recv)
    assert_levels_equal(cut, [x[:n] for x in whole])


def test_orders_far_from_the_market_are_fine():
    m = random_messages(3)
    adds = np.flatnonzero(m["action"] == b"A")
    m["price"][adds[5]], m["price"][adds[50]] = TICK, 200_000_000 * TICK
    assert_levels_equal(book_levels(m, TICK), book_levels_reference(m, TICK))
    assert_frame_equal(top_of_book(m, TICK), top_of_book_reference(m, TICK))


def test_messages_out_of_order_are_refused():
    m = random_messages(0)
    m["ts_recv"][10] = 0
    with pytest.raises(ValueError, match="order"):
        book_levels(m, TICK)
