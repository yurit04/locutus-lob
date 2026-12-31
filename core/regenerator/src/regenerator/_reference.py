"""Slow and obviously correct versions of the replays, for tests."""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import polars as pl

from ._book import COLUMNS, LAST, MISSING, Levels


def _books(messages: np.ndarray):
    """After each event: its last message and, per side, {price: [size of each order]}."""
    orders: dict[int, tuple[bytes, int, int]] = {}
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
            sides = {b"B": defaultdict(list), b"A": defaultdict(list)}
            for side, price, size in orders.values():
                sides[side][price].append(size)
            yield m, sides[b"B"], sides[b"A"]


def top_of_book_reference(messages: np.ndarray, tick: int) -> pl.DataFrame:
    out, last = [], None
    for m, bids, asks in _books(messages):
        now = []
        for levels, pick in ((bids, max), (asks, min)):
            best = pick(levels, default=None)
            at = levels[best] if best is not None else []
            now += [best, sum(at), len(at)]
        if now != last:
            out.append([int(m["ts_recv"]), int(m["ts_event"]), *now])
            last = now
    names = ("ts_recv", "ts_event", *COLUMNS)
    return pl.DataFrame(out, schema=dict.fromkeys(names, pl.Int64), orient="row")


def book_levels_reference(
    messages: np.ndarray, tick: int, depth: int = 10, start: int | None = None, end: int | None = None
) -> Levels:
    out, last = [], None
    for m, bids, asks in _books(messages):
        ts = int(m["ts_recv"])
        if (start is not None and ts < start) or (end is not None and ts >= end):
            continue
        price, size = [], []
        for levels, high_first in ((bids, True), (asks, False)):
            best = sorted(levels, reverse=high_first)[:depth]
            gap = depth - len(best)
            price.append([p // tick for p in best] + [MISSING] * gap)
            size.append([sum(levels[p]) for p in best] + [0] * gap)
        if (price, size) != last:
            out.append((ts, int(m["ts_event"]), price, size))
            last = (price, size)
    recv, event, price, size = zip(*out)
    return Levels(np.array(recv), np.array(event), np.array(price, np.int32), np.array(size, np.int32))
