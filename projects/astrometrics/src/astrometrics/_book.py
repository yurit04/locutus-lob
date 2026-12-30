"""Best bid and offer replayed from market-by-order messages.

Only the touch, for exploration; a full replay engine belongs in its own core package.
"""

from __future__ import annotations

import numba
import numpy as np
import polars as pl

ADD, CANCEL, MODIFY, CLEAR = (ord(c) for c in "ACMR")
BID, ASK = ord("B"), ord("A")
LAST = 128  # flag: last message of an exchange event, after which the book is consistent
UNDEFINED = np.iinfo(np.int64).max
COLUMNS = ("bid_px", "bid_sz", "bid_ct", "ask_px", "ask_sz", "ask_ct")
MAX_LEVELS = 20_000_000


@numba.njit(cache=True)
def _replay(action, side, level, size, order, flags, n_orders, n_levels):
    """Row index and touch after every event that changed the touch.

    `level` is the price in ticks above the lowest price, `order` a dense order number.
    """
    n = len(action)
    o_level = np.zeros(n_orders, np.int64)
    o_size = np.zeros(n_orders, np.int64)  # 0: not resting
    o_side = np.zeros(n_orders, np.int8)  # 0 bid, 1 ask
    sz = np.zeros((2, n_levels), np.int64)
    ct = np.zeros((2, n_levels), np.int64)
    best = np.array([-1, n_levels])
    rows = np.empty(n, np.int64)
    out = np.empty((n, 6), np.int64)
    last = np.full(6, -2, np.int64)
    k = 0
    for i in range(n):
        a = action[i]
        if a == CLEAR:
            o_size[:] = 0
            sz[:] = 0
            ct[:] = 0
            best[0], best[1] = -1, n_levels
        elif a in (ADD, CANCEL, MODIFY):
            o = order[i]
            if o_size[o] > 0:  # take the change, or the whole order if it is replaced, off its level
                s, p = o_side[o], o_level[o]
                off = min(size[i], o_size[o]) if a == CANCEL else o_size[o]
                o_size[o] -= off
                sz[s, p] -= off
                if o_size[o] == 0:
                    ct[s, p] -= 1
                    if ct[s, p] == 0 and p == best[s]:
                        step = -1 if s == 0 else 1
                        while 0 <= p < n_levels and ct[s, p] == 0:
                            p += step
                        best[s] = p
            if a != CANCEL and size[i] > 0 and (side[i] == BID or side[i] == ASK):
                s = 0 if side[i] == BID else 1
                p = level[i]
                o_side[o], o_level[o], o_size[o] = s, p, size[i]
                sz[s, p] += size[i]
                ct[s, p] += 1
                if (s == 0 and p > best[0]) or (s == 1 and p < best[1]):
                    best[s] = p
        if flags[i] & LAST:
            b, q = best[0], best[1]
            now = (
                b, sz[0, b] if b >= 0 else 0, ct[0, b] if b >= 0 else 0,
                q, sz[1, q] if q < n_levels else 0, ct[1, q] if q < n_levels else 0,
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


def top_of_book(messages: np.ndarray, tick: int) -> pl.DataFrame:
    """The touch after each event that changed it, from one day of MBO messages.

    `messages` is what `assimilator.load_mbo_array` returns and `tick` the contract's
    `min_price_increment`; prices are in units of 1e-9 and null on an empty side. A row is
    known from its `ts_recv` on. Implied liquidity from spreads is not in MBO data, so the
    real touch can be tighter or deeper.
    """
    px = messages["price"]
    on_book = np.isin(messages["action"], [b"A", b"M"]) & (px != UNDEFINED)
    if not on_book.any():
        raise ValueError("no orders in these messages")
    low, high = int(px[on_book].min()), int(px[on_book].max())
    if ((px[on_book] - low) % tick).any():
        raise ValueError(f"prices are not multiples of the tick {tick}")
    n_levels = (high - low) // tick + 1
    if n_levels > MAX_LEVELS:
        raise ValueError(f"{n_levels} price levels between {low} and {high}")
    level = np.where(on_book, (px - low) // tick, 0)
    ids, order = np.unique(messages["order_id"], return_inverse=True)
    rows, touch = _replay(
        np.ascontiguousarray(messages["action"]).view(np.uint8),
        np.ascontiguousarray(messages["side"]).view(np.uint8),
        level, messages["size"].astype(np.int64), order, messages["flags"].copy(),
        len(ids), n_levels,
    )  # fmt: skip
    return _frame(messages, rows, touch, low, tick, n_levels)


def _frame(messages, rows, touch, low, tick, n_levels) -> pl.DataFrame:
    out = pl.DataFrame(
        {
            "ts_recv": messages["ts_recv"][rows].astype(np.int64),
            "ts_event": messages["ts_event"][rows].astype(np.int64),
            **{c: touch[:, i] for i, c in enumerate(COLUMNS)},
        }
    )
    empty = {"bid_px": -1, "ask_px": n_levels}
    return out.with_columns(
        pl.when(pl.col(c) != none).then(pl.col(c) * tick + low).alias(c)
        for c, none in empty.items()
    )


def top_of_book_reference(messages: np.ndarray, tick: int) -> pl.DataFrame:
    """Slow and obviously correct version of `top_of_book`, for tests."""
    orders: dict[int, tuple[bytes, int, int]] = {}
    out, last = [], None
    for m in messages:
        action, oid = m["action"], int(m["order_id"])
        if action == b"R":
            orders.clear()
        elif action == b"C" and oid in orders:
            side, price, size = orders.pop(oid)
            if size > m["size"]:
                orders[oid] = (side, price, size - int(m["size"]))
        elif action in (b"A", b"M"):
            orders.pop(oid, None)
            if m["size"] > 0 and m["side"] in (b"A", b"B"):
                orders[oid] = (bytes(m["side"]), int(m["price"]), int(m["size"]))
        if m["flags"] & LAST:
            now = []
            for side, pick in ((b"B", max), (b"A", min)):
                resting = [(p, s) for x, p, s in orders.values() if x == side]
                best = pick((p for p, _ in resting), default=None)
                at = [s for p, s in resting if p == best]
                now += [best, sum(at), len(at)]
            if now != last:
                out.append([int(m["ts_recv"]), int(m["ts_event"]), *now])
                last = now
    return pl.DataFrame(out, schema=dict.fromkeys(("ts_recv", "ts_event", *COLUMNS), pl.Int64), orient="row")
