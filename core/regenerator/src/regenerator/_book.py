"""The order book after each exchange event, replayed from market-by-order messages."""

from __future__ import annotations

from typing import NamedTuple

import numba
import numpy as np
import polars as pl

ADD, CANCEL, MODIFY, CLEAR = (ord(c) for c in "ACMR")
BID, ASK = ord("B"), ord("A")
LAST = 128  # flag: last message of an exchange event, after which the book is consistent
UNDEFINED = np.iinfo(np.int64).max
MISSING = np.iinfo(np.int32).min  # price of a level that does not exist
COLUMNS = ("bid_px", "bid_sz", "bid_ct", "ask_px", "ask_sz", "ask_ct")


class Levels(NamedTuple):
    """Book states: arrays of n rows; `price` and `size` are n x 2 x depth (bid 0, ask 1; best first)."""

    ts_recv: np.ndarray  # a row is known from here on
    ts_event: np.ndarray
    price: np.ndarray  # int32, in ticks (cast before multiplying by the tick), MISSING if no such level
    size: np.ndarray  # int32, contracts, 0 where there is no such level


class _State(NamedTuple):
    o_level: np.ndarray  # per order
    o_size: np.ndarray  # 0: not resting
    o_side: np.ndarray  # 0 bid, 1 ask
    sz: np.ndarray  # per side and level, a level being the rank of a price among those of the day
    ct: np.ndarray
    best: np.ndarray  # per side: level of the best price; -1 / n_levels if empty
    used: np.ndarray  # per side: number of levels with orders


@numba.njit(cache=True)
def _empty(n_orders, n_levels):
    return _State(
        np.zeros(n_orders, np.int64), np.zeros(n_orders, np.int64), np.zeros(n_orders, np.int8),
        np.zeros((2, n_levels), np.int64), np.zeros((2, n_levels), np.int64),
        np.array([-1, n_levels]), np.zeros(2, np.int64),
    )  # fmt: skip


@numba.njit(cache=True)
def _apply(b, action, side, level, size, o):
    """One message applied to the book `b`. `o` is a dense order number."""
    n_levels = b.sz.shape[1]
    if action == CLEAR:
        b.o_size[:] = 0
        b.sz[:] = 0
        b.ct[:] = 0
        b.used[:] = 0
        b.best[0], b.best[1] = -1, n_levels
        return
    if action != ADD and action != CANCEL and action != MODIFY:
        return
    if b.o_size[o] > 0:  # take the change, or the whole order if it is replaced, off its level
        s, p = b.o_side[o], b.o_level[o]
        off = min(size, b.o_size[o]) if action == CANCEL else b.o_size[o]
        b.o_size[o] -= off
        b.sz[s, p] -= off
        if b.o_size[o] == 0:
            b.ct[s, p] -= 1
            if b.ct[s, p] == 0:
                b.used[s] -= 1
                if b.used[s] == 0:
                    b.best[s] = -1 if s == 0 else n_levels
                elif p == b.best[s]:
                    step = -1 if s == 0 else 1
                    while b.ct[s, p] == 0:
                        p += step
                    b.best[s] = p
    if action != CANCEL and size > 0 and side in (BID, ASK):
        s = 0 if side == BID else 1
        b.o_side[o], b.o_level[o], b.o_size[o] = s, level, size
        b.sz[s, level] += size
        b.used[s] += b.ct[s, level] == 0
        b.ct[s, level] += 1
        if (s == 0 and level > b.best[0]) or (s == 1 and level < b.best[1]):
            b.best[s] = level


@numba.njit(cache=True)
def _touch(action, side, level, size, order, flags, n_orders, n_levels):
    """Row index and touch after every event that changed the touch."""
    n = len(action)
    b = _empty(n_orders, n_levels)
    rows = np.empty(n, np.int64)
    out = np.empty((n, 6), np.int64)
    last = np.full(6, -2, np.int64)
    k = 0
    for i in range(n):
        _apply(b, action[i], side[i], level[i], size[i], order[i])
        if not flags[i] & LAST:
            continue
        bid, ask = b.best[0], b.best[1]
        now = (
            bid, b.sz[0, bid] if bid >= 0 else 0, b.ct[0, bid] if bid >= 0 else 0,
            ask, b.sz[1, ask] if ask < n_levels else 0, b.ct[1, ask] if ask < n_levels else 0,
        )  # fmt: skip
        changed = False
        for j in range(6):
            if now[j] != last[j]:
                changed = True
                last[j] = now[j]
        if changed:
            rows[k] = i
            out[k] = last
            k += 1
    return rows[:k].copy(), out[:k].copy()


@numba.njit(cache=True)
def _levels(
    action, side, level, size, order, flags, n_orders, n_levels, first, stop, ticks, rows, price, volume
):
    """Fills `rows`, `price`, `volume` for events in rows [first, stop); returns how many."""
    depth = price.shape[2]
    b = _empty(n_orders, n_levels)
    k = 0
    for i in range(stop):
        _apply(b, action[i], side[i], level[i], size[i], order[i])
        if i < first or not flags[i] & LAST:
            continue
        changed = k == 0
        for s in range(2):
            p, step = b.best[s], -1 if s == 0 else 1
            found = min(depth, b.used[s])
            for j in range(depth):
                if j < found:
                    while b.ct[s, p] == 0:
                        p += step
                    price[k, s, j], volume[k, s, j] = ticks[p], b.sz[s, p]
                    p += step
                else:
                    price[k, s, j], volume[k, s, j] = MISSING, 0
                if k > 0 and (
                    price[k, s, j] != price[k - 1, s, j] or volume[k, s, j] != volume[k - 1, s, j]
                ):
                    changed = True
        if changed:
            rows[k] = i
            k += 1
    return k


def _prepare(messages: np.ndarray, tick: int):
    """Arguments of the compiled loops, plus the price of every level in ticks.

    Levels are the prices that occur, in order, so a stray order far from the market costs nothing.
    """
    px = messages["price"]
    on_book = np.isin(messages["action"], [b"A", b"M"]) & (px != UNDEFINED)
    if not on_book.any():
        raise ValueError("no orders in these messages")
    prices, rank = np.unique(px[on_book], return_inverse=True)
    if (prices % tick).any():
        raise ValueError(f"prices are not multiples of the tick {tick}")
    level = np.zeros(len(px), np.int64)
    level[on_book] = rank
    ids, order = np.unique(messages["order_id"], return_inverse=True)
    args = (
        np.ascontiguousarray(messages["action"]).view(np.uint8),
        np.ascontiguousarray(messages["side"]).view(np.uint8),
        level, messages["size"].astype(np.int64), order, messages["flags"].copy(), len(ids), len(prices),
    )  # fmt: skip
    return args, prices // tick


def top_of_book(messages: np.ndarray, tick: int) -> pl.DataFrame:
    """The touch after each event that changed it, from one day of MBO messages.

    `messages` is what `assimilator.load_mbo_array` returns and `tick` the contract's
    `min_price_increment`; prices are in units of 1e-9 and null on an empty side. A row is
    known from its `ts_recv` on. Implied liquidity from spreads is not in MBO data, so the
    real touch can be tighter or deeper.
    """
    args, ticks = _prepare(messages, tick)
    rows, touch = _touch(*args)
    out = pl.DataFrame(
        {
            "ts_recv": messages["ts_recv"][rows].astype(np.int64),
            "ts_event": messages["ts_event"][rows].astype(np.int64),
            **{c: touch[:, i] for i, c in enumerate(COLUMNS)},
        }
    )
    # An empty side has level -1 (bid) or one past the last (offer): no price.
    price = pl.Series([*(ticks * tick).tolist(), None], dtype=pl.Int64)
    return out.with_columns(
        price.gather(np.where(touch[:, i] < 0, len(ticks), touch[:, i])).alias(COLUMNS[i]) for i in (0, 3)
    )


def book_levels(
    messages: np.ndarray, tick: int, depth: int = 10, start: int | None = None, end: int | None = None
) -> Levels:
    """The best `depth` price levels per side after each event that changed any of them.

    Takes the same arguments as `top_of_book`. Levels are those with orders, so prices can skip ticks.
    `start` and `end` (ns, `ts_recv`, end exclusive) limit the rows returned; the replay itself always
    begins with the first message, since the book needs the day's opening snapshot. The first row is
    the first event in the window. 160 bytes a row at depth 10: a busy ES session is about 2 GB.
    """
    args, ticks = _prepare(messages, tick)
    if np.abs(ticks).max() > np.iinfo(np.int32).max:
        raise ValueError("prices do not fit in int32 ticks")
    ts = messages["ts_recv"].astype(np.int64)
    if (np.diff(ts) < 0).any():
        raise ValueError("messages are not in ts_recv order")
    first = 0 if start is None else int(np.searchsorted(ts, start))
    stop = len(ts) if end is None else int(np.searchsorted(ts, end))
    n = int(np.count_nonzero(args[5][first:stop] & LAST)) + 1  # one spare row to compare in
    rows = np.empty(n, np.int64)
    price, size = np.empty((n, 2, depth), np.int32), np.empty((n, 2, depth), np.int32)
    k = _levels(*args, first, stop, ticks.astype(np.int32), rows, price, size)
    rows = rows[:k]
    return Levels(ts[rows], messages["ts_event"][rows].astype(np.int64), price[:k], size[:k])
