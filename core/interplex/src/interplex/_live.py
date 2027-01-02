"""Readers of the recordings: order books sampled on a time grid, trades, and gaps."""

from __future__ import annotations

import datetime as dt
import functools
import io
import itertools
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

import numba as nb
import numpy as np
import orjson
import polars as pl
import zstandard

from ._config import HORIZONS, NS, Settings, load_settings
from ._history import _iso_ns
from ._store import days, to_ns

EXCHANGES = ("coinbase", "kraken", "bitstamp", "gemini")
PERPETUALS = ("coinbase-perp",)  # Coinbase's US-regulated Bitcoin perpetual
CONTRACT_SIZE = {"coinbase-perp": 0.01}  # BTC; sizes are returned in BTC
# Polymarket US: always the window that is open at that moment; prices are those of Up.
CONTRACTS = {"polymarket-5m": "5m", "polymarket-15m": "15m"}
CENT = 100  # book prices are kept as integer cents
RESET = 2  # side code of "forget the book": the next updates are a snapshot
DEPTH_LIMIT = {"kraken": 100}  # the feed covers only this many levels; drop what falls out

TRADE_SCHEMA = {"ts_recv": pl.Int64, "ts": pl.Int64, "price": pl.Float64, "size": pl.Float64,
                "side": pl.Int8}  # fmt: skip


class Books(NamedTuple):
    """State of one book at each grid time: what had been received by then, never later."""

    ts: np.ndarray  # (n,) grid times, ns
    age: np.ndarray  # (n,) ns since the last book message; -1 when there is no valid book
    price: np.ndarray  # (n, 2, depth) side 0 bid, 1 ask, best first; NaN for a missing level
    size: np.ndarray  # (n, 2, depth)


def _files(settings: Settings | None, feed: str, start: int, end: int) -> list[tuple[int, Path]]:
    """(opening time, path) of the connections that can hold data of [start, end)."""
    known = (*EXCHANGES, *PERPETUALS, *CONTRACTS)
    if feed not in known:
        raise ValueError(f"unknown feed {feed!r}: {', '.join(known)}")
    folder = "polymarket" if feed in CONTRACTS else feed
    root = (settings or load_settings()).root / "live" / folder
    found = []
    for day in days(start - 86_400 * NS, end):
        for path in (root / f"{day}").glob("*.zst"):
            opened = dt.datetime.strptime(f"{day} {path.stem}", "%Y-%m-%d %H%M%S.%f")
            found.append((int(opened.replace(tzinfo=dt.UTC).timestamp() * 1e6) * 1000, path))
    found.sort()
    before = [f for f in found if f[0] <= start]
    # A connection lasts an hour, so the two opened last before `start` cover it.
    return before[-2:] + [f for f in found if start < f[0] < end]


def read_lines(path: Path) -> Iterator[tuple[int, bytes]]:
    """(receive time, message); stops quietly where a killed recorder left off."""
    with open(path, "rb") as raw:
        stream = io.BufferedReader(zstandard.ZstdDecompressor().stream_reader(raw), 1 << 20)
        for line in stream:
            stamp, tab, message = line.partition(b"\t")
            if not tab or not message.endswith(b"\n"):
                return
            yield int(stamp), message


@functools.lru_cache(maxsize=4096)
def _slug_window(slug: str) -> tuple[str, int]:
    """(horizon, start) of a market slug such as cpc-btc-updown-5m-2027-01-02-0100z."""
    horizon, _, start = slug.partition("-updown-")[2].partition("-")
    opened = dt.datetime.strptime(start, "%Y-%m-%d-%H%Mz").replace(tzinfo=dt.UTC)
    return horizon, int(opened.timestamp()) * NS


def _contract_updates(
    horizon: str, lines: Iterator[tuple[int, bytes]], depth: int
) -> Iterator[tuple[int, int, float, float]]:
    """(receive time, side, price, size) of the open window's book. Every message is a whole book."""
    step, mark, current = HORIZONS[horizon] * NS, f"-updown-{horizon}-".encode(), None
    for stamp, message in lines:
        window = stamp // step * step
        if window != current:
            if current is not None:
                yield window, RESET, 0.0, 0.0  # the old window's book ends when the next one opens
            current = window
        if b'"marketData":{' not in message[:200] or mark not in message[:300]:
            continue
        body = orjson.loads(message)["marketData"]
        if _slug_window(body["marketSlug"]) != (horizon, window):
            continue
        yield stamp, RESET, 0.0, 0.0
        for side, name in enumerate(("bids", "offers")):
            for level in body.get(name, ())[:depth]:
                yield stamp, side, float(level["px"]["value"]), float(level["qty"])


def _book_updates(feed: str, message: bytes) -> Iterator[tuple[int, float, float]]:
    """(side, price, new size) of one message. Nothing when it is not about the book."""
    if feed in ("coinbase", "coinbase-perp"):
        unit = CONTRACT_SIZE.get(feed, 1.0)
        if b'"l2_data"' not in message[:40]:
            return
        for event in orjson.loads(message)["events"]:
            if event["type"] == "snapshot":
                yield RESET, 0.0, 0.0
            for u in event["updates"]:
                size = float(u["new_quantity"]) * unit
                yield int(u["side"] != "bid"), float(u["price_level"]), size
    elif feed == "kraken":
        if not message.startswith(b'{"channel":"book"'):
            return
        body = orjson.loads(message)
        if body["type"] == "snapshot":
            yield RESET, 0.0, 0.0
        for side, name in enumerate(("bids", "asks")):
            for level in body["data"][0][name]:
                yield side, level["price"], level["qty"]
    elif feed == "bitstamp":
        body = orjson.loads(message)
        if body.get("event") != "data" or not body["channel"].startswith("order_book"):
            return
        yield RESET, 0.0, 0.0
        for side, name in enumerate(("bids", "asks")):
            for price, size in body["data"][name]:
                yield side, float(price), float(size)
    elif feed == "gemini":
        body = orjson.loads(message)
        if body.get("type") != "l2_updates":
            return
        for side, price, size in body["changes"]:
            yield int(side != "buy"), float(price), float(size)


def _flatten(feed: str, path: Path, until: int, depth: int):
    """Book updates of one connection as arrays, and when its last message of any kind came."""
    last = 0

    def alive() -> Iterator[tuple[int, bytes]]:
        nonlocal last
        for line in itertools.takewhile(lambda line: line[0] < until, read_lines(path)):
            last = line[0]
            yield line

    lines = alive()
    if feed in CONTRACTS:
        updates = _contract_updates(CONTRACTS[feed], lines, depth)
    else:
        updates = ((t, *u) for t, message in lines for u in _book_updates(feed, message))
    recv, sides, prices, sizes = [], [], [], []
    for stamp, side, price, size in updates:
        recv.append(stamp)
        sides.append(side)
        prices.append(round(price * CENT))
        sizes.append(size)
    return (np.array(recv, np.int64), np.array(sides, np.int8), np.array(prices, np.int64),
            np.array(sizes, np.float64)), last  # fmt: skip


@nb.njit(cache=True)
def _apply(keys, sizes, n, key, size):
    """Set one level of a side held as ascending keys, best (largest) last. Returns the new length."""
    lo, hi = 0, n
    while lo < hi:
        mid = (lo + hi) // 2
        if keys[mid] < key:
            lo = mid + 1
        else:
            hi = mid
    if lo < n and keys[lo] == key:
        if size > 0:
            sizes[lo] = size
            return n
        for i in range(lo, n - 1):
            keys[i], sizes[i] = keys[i + 1], sizes[i + 1]
        return n - 1
    if size <= 0:
        return n
    for i in range(n, lo, -1):
        keys[i], sizes[i] = keys[i - 1], sizes[i - 1]
    keys[lo], sizes[lo] = key, size
    return n + 1


@nb.njit(cache=True)
def _replay(recv, sides, prices, sizes, grid, depth, limit, out_age, out_price, out_size):
    """Fill the grid rows from the first message of this connection on."""
    capacity = len(recv) + 1
    keys = np.empty((2, capacity), np.int64)
    held = np.empty((2, capacity), np.float64)
    count = np.zeros(2, np.int64)
    i, n = 0, len(recv)
    for g in range(len(grid)):
        while i < n and recv[i] <= grid[g]:
            stamp = recv[i]
            while i < n and recv[i] == stamp:  # a message applies as a whole
                s = sides[i]
                if s == 2:
                    count[:] = 0
                else:
                    key = prices[i] if s == 0 else -prices[i]
                    count[s] = _apply(keys[s], held[s], count[s], key, sizes[i])
                i += 1
            if limit:
                for s in range(2):
                    extra = count[s] - limit
                    if extra > 0:
                        for k in range(limit):
                            keys[s, k], held[s, k] = keys[s, k + extra], held[s, k + extra]
                        count[s] = limit
        if count[0] == 0 and count[1] == 0:
            continue
        out_age[g] = grid[g] - recv[i - 1]
        for s in range(2):
            for d in range(depth):
                k = count[s] - 1 - d
                out_price[g, s, d] = abs(keys[s, k]) / 100 if k >= 0 else np.nan
                out_size[g, s, d] = held[s, k] if k >= 0 else 0.0


def load_books(
    feed: str,
    start: dt.date | int,
    end: dt.date | int,
    *,
    every: int = 100_000_000,
    depth: int = 10,
    settings: Settings | None = None,
) -> Books:
    """The book of one feed every `every` ns over [start, end)."""
    a, b = to_ns(start), to_ns(end)
    grid = np.arange(a, b, every, dtype=np.int64)
    n = len(grid)
    age = np.full(n, -1, np.int64)
    price, size = np.full((n, 2, depth), np.nan), np.zeros((n, 2, depth))
    for _, path in _files(settings, feed, a, b):
        updates, last = _flatten(feed, path, b, depth)
        if not len(updates[0]):
            continue
        # From its first message to its last, a newer connection replaces the older one's rows.
        lo, hi = np.searchsorted(grid, (updates[0][0], last + NS))
        _replay(*updates, grid[lo:hi], depth, DEPTH_LIMIT.get(feed, 0),
                age[lo:hi], price[lo:hi], size[lo:hi])  # fmt: skip
    return Books(grid, age, price, size)


def _trades(feed: str, stamp: int, message: bytes) -> Iterator[tuple]:
    if feed in ("coinbase", "coinbase-perp") and b'"market_trades"' in message[:40]:
        for event in orjson.loads(message)["events"]:
            for t in event["trades"]:
                side = -1 if t["side"] == "BUY" else 1  # Coinbase names the resting side
                yield (
                    t["trade_id"],
                    stamp,
                    _iso_ns(t["time"]),
                    float(t["price"]),
                    float(t["size"]) * CONTRACT_SIZE.get(feed, 1.0),
                    side,
                )
    elif feed == "kraken" and message.startswith(b'{"channel":"trade"'):
        for t in orjson.loads(message)["data"]:
            side = 1 if t["side"] == "buy" else -1
            yield t["trade_id"], stamp, _iso_ns(t["timestamp"]), t["price"], t["qty"], side
    elif feed == "bitstamp" and b'"event":"trade"' in message:
        t = orjson.loads(message)["data"]
        side = 1 if t["type"] == 0 else -1
        yield (
            t["id"],
            stamp,
            int(t["microtimestamp"]) * 1000,
            float(t["price"]),
            float(t["amount"]),
            side,
        )
    elif feed == "gemini" and b'"type":"trade"' in message[-200:] and b'"changes"' not in message:
        t = orjson.loads(message)
        side = 1 if t["side"] == "buy" else -1
        yield (
            t["tid"],
            stamp,
            t["timestamp"] * 1_000_000,
            float(t["price"]),
            float(t["quantity"]),
            side,
        )
    elif feed in CONTRACTS and b'"trade":{' in message[:200]:
        t = orjson.loads(message)["trade"]
        horizon, window = _slug_window(t["marketSlug"])
        if horizon == CONTRACTS[feed]:
            side = 1 if t["taker"]["side"] == "ORDER_SIDE_BUY" else -1
            price, size = float(t["price"]["value"]), float(t["quantity"]["value"])
            yield t["id"], stamp, _iso_ns(t["tradeTime"]), price, size, side, window


def load_trades(
    feed: str, start: dt.date | int, end: dt.date | int, *, settings: Settings | None = None
) -> pl.DataFrame:
    """`ts_recv, ts, price, size, side`: trades received in [start, end); `side` is the taker's.

    A `CONTRACTS` feed adds `window`; there, side +1 means the taker moved towards Up.
    """
    a, b = to_ns(start), to_ns(end)
    rows = [
        row
        for _, path in _files(settings, feed, a, b)
        for stamp, message in read_lines(path)
        if a <= stamp < b
        for row in _trades(feed, stamp, message)
    ]
    schema = {"id": pl.String, **TRADE_SCHEMA}
    if feed in CONTRACTS:
        schema["window"] = pl.Int64
    frame = pl.DataFrame([(str(r[0]), *r[1:]) for r in rows], schema=schema, orient="row")
    # Overlapping connections and opening snapshots repeat trades: keep the first sight of each.
    return frame.sort("ts_recv").unique("id", keep="first", maintain_order=True).drop("id")


def gaps(
    feed: str, start: dt.date | int, end: dt.date | int, *, longest: float = 5.0,
    settings: Settings | None = None,
) -> pl.DataFrame:  # fmt: skip
    """`start, end`: stretches of [start, end) with no message for more than `longest` seconds."""
    a, b, limit = to_ns(start), to_ns(end), int(longest * NS)
    spans = []
    for _, path in _files(settings, feed, a, b):
        first = last = None
        for stamp, _message in read_lines(path):
            if last is not None and stamp - last > limit:
                spans.append((first, last))
                first = stamp
            first, last = first or stamp, stamp
        if last is not None:
            spans.append((first, last))
    rows, covered = [], a
    for first, last in sorted(spans):
        if first - covered > limit:
            rows.append((covered, min(first, b)))
        covered = max(covered, last)
        if covered >= b:
            break
    if b - covered > limit:
        rows.append((covered, b))
    return pl.DataFrame(rows, schema={"start": pl.Int64, "end": pl.Int64}, orient="row")
