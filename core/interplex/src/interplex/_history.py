"""Downloads of public history: settlement averages, contract quotes, Kalshi trades."""

from __future__ import annotations

import datetime as dt
import logging
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor

import httpx
import polars as pl

from ._config import HORIZONS, NS, SLUG_PREFIX, Settings
from ._store import day_ns, lock, write_parquet

log = logging.getLogger("interplex")

GATEWAY = "https://gateway.polymarket.us/v1"
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
KALSHI_SERIES = "KXBTC15M"

INDEX_SCHEMA = {"ts": pl.Int64, "avg": pl.Float64, "fresh": pl.Boolean}
QUOTE_SCHEMA = {
    "window": pl.Int64, "ts_label": pl.Int64, "ts_known": pl.Int64,
    "bid": pl.Float64, "ask": pl.Float64,
}  # fmt: skip
KALSHI_SCHEMA = {
    "window": pl.Int64, "ts": pl.Int64, "price": pl.Float64,
    "size": pl.Float64, "side": pl.Int8,
}  # fmt: skip


class Api:
    """GET with a request rate and retries; safe to call from several threads."""

    def __init__(self, per_second: float, transport: httpx.BaseTransport | None = None):
        self._http = httpx.Client(
            timeout=20, transport=transport, headers={"User-Agent": "research"}
        )
        self._gap, self._next, self._lock = 1 / per_second, 0.0, threading.Lock()

    def get(self, url: str, params: dict) -> dict:
        for attempt in range(6):
            with self._lock:
                at = self._next = max(time.monotonic(), self._next + self._gap)
            time.sleep(max(0.0, at - time.monotonic()))
            try:
                reply = self._http.get(url, params=params)
            except httpx.TransportError:
                if attempt == 5:
                    raise
            else:
                if reply.status_code != 429 and reply.status_code < 500:
                    reply.raise_for_status()
                    return reply.json()
                if attempt == 5:
                    reply.raise_for_status()
            time.sleep(2.0**attempt)
        raise AssertionError("unreachable")


def slug(asset: str, horizon: str, window: int) -> str:
    """Polymarket US market slug of the window that starts at `window` (ns)."""
    start = dt.datetime.fromtimestamp(window // NS, dt.UTC)
    return f"{SLUG_PREFIX[asset]}-updown-{horizon}-{start:%Y-%m-%d-%H%M}z"


def _index_day(api: Api, asset: str, day: dt.date) -> pl.DataFrame:
    first, rows = day_ns(day) // NS, []
    for start in range(first, first + 86_400, 3600):
        series = api.get(f"{GATEWAY}/asset-prices/history", {
            "assets": f"crypto:{asset}", "from": start, "to": start + 3599,
            "bucket": "ASSET_PRICE_BUCKET_1S",
        })["series"]  # fmt: skip
        for c in series[0]["candles"] if series else ():
            rows.append((c["timestamp"] * NS, float(c["close"]), c["tickCount"] == 60))
    return pl.DataFrame(rows, schema=INDEX_SCHEMA, orient="row").unique("ts").sort("ts")


def _quotes_window(api: Api, asset: str, horizon: str, window: int) -> list[tuple]:
    start, length = window // NS, HORIZONS[horizon]
    points = api.get(f"{GATEWAY}/price-history", {
        "symbol": slug(asset, horizon, window), "fidelity": 1,
        "timestamp.startTimestamp": start - 120, "timestamp.endTimestamp": start + length,
    }).get("history", [])  # fmt: skip
    rows = []
    for p in points:
        label, ask, no_ask = int(p["timestamp"]), p.get("longPrice"), p.get("shortPrice")
        if label < start + length and ask is not None and no_ask is not None:
            # The point labelled 12:00 is the last one seen before 12:01.
            rows.append((window, label * NS, (label + 60) * NS, 1 - no_ask, ask))
    return rows


def _quotes_day(api: Api, asset: str, horizon: str, day: dt.date) -> pl.DataFrame:
    first, step = day_ns(day), HORIZONS[horizon] * NS
    with ThreadPoolExecutor(8) as pool:
        found = pool.map(
            lambda w: _quotes_window(api, asset, horizon, w),
            range(first, first + 86_400 * NS, step),
        )
        rows = [row for window in found for row in window]
    return pl.DataFrame(rows, schema=QUOTE_SCHEMA, orient="row").sort("window", "ts_label")


def _iso_ns(text: str) -> int:
    """ISO time with up to nanoseconds, to integer ns (datetime would drop digits)."""
    head, _, frac = text.rstrip("Z").partition(".")
    seconds = int(dt.datetime.fromisoformat(head + "+00:00").timestamp())
    return seconds * NS + int(frac.ljust(9, "0")[:9] or 0)


def _kalshi_day(api: Api, day: dt.date) -> pl.DataFrame:
    """Every trade of the windows that start on `day`. `side` is the taker's: +1 bought Up."""
    first, rows = day_ns(day) // NS, []
    markets = api.get(f"{KALSHI}/markets", {
        "series_ticker": KALSHI_SERIES, "limit": 200,
        "min_close_ts": first + 1, "max_close_ts": first + 86_400 + 900,
    })["markets"]  # fmt: skip
    for market in markets:
        window = _iso_ns(market["close_time"]) - 900 * NS
        if not day_ns(day) <= window < day_ns(day) + 86_400 * NS:
            continue
        cursor = ""
        while True:
            page = api.get(f"{KALSHI}/markets/trades", {
                "ticker": market["ticker"], "limit": 1000, **({"cursor": cursor} if cursor else {}),
            })  # fmt: skip
            for t in page["trades"]:
                side = 1 if t["taker_side"] == "yes" else -1
                rows.append((window, _iso_ns(t["created_time"]), float(t["yes_price_dollars"]),
                             float(t["count_fp"]), side))  # fmt: skip
            if not (cursor := page.get("cursor")):
                break
    return pl.DataFrame(rows, schema=KALSHI_SCHEMA, orient="row").sort("ts")


def backfill(
    kind: str,
    start: dt.date,
    end: dt.date | None = None,
    *,
    asset: str = "btc",
    horizon: str = "5m",
    settings: Settings,
    api: Api | None = None,
) -> list[dt.date]:
    """Download the missing complete UTC days of [start, end); returns the days written.

    `kind` is index, quotes or kalshi. Newest first, so an interrupted run leaves the useful end.
    """
    today = dt.datetime.now(dt.UTC).date()
    end = min(end or today, today)
    fetch: Callable[[dt.date], pl.DataFrame]
    if kind == "index":
        folder, api = f"index/{asset}", api or Api(10)
        fetch = lambda d: _index_day(api, asset, d)  # noqa: E731
    elif kind == "quotes":
        folder, api = f"quotes/{asset}-{horizon}", api or Api(10)
        fetch = lambda d: _quotes_day(api, asset, horizon, d)  # noqa: E731
    elif kind == "kalshi":
        folder, api = f"kalshi/{KALSHI_SERIES}", api or Api(3)
        fetch = lambda d: _kalshi_day(api, d)  # noqa: E731
    else:
        raise ValueError(f"unknown kind {kind!r}: index, quotes or kalshi")

    target, written = settings.root / folder, []
    wanted: Iterable[int] = range((end - start).days - 1, -1, -1)
    with lock(settings.root, f"backfill-{folder.replace('/', '-')}"):
        for offset in wanted:
            day = start + dt.timedelta(days=offset)
            if (target / f"{day}.parquet").exists():
                continue
            frame = fetch(day)
            if frame.is_empty():
                log.info("%s %s: nothing published", folder, day)
                continue
            write_parquet(frame, target / f"{day}.parquet")
            written.append(day)
            log.info("%s %s: %s rows", folder, day, f"{frame.height:,}")
    return written
