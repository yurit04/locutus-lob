"""The live recorder: raw WebSocket messages, each with its local receive time.

One file per connection, `<receive ns>\\t<message>` a line, zstd-compressed. Every file opens with the
feed's own snapshot, so it can be replayed alone. Connections are replaced on the hour, the new one
opened before the old one closes, so files overlap instead of leaving a hole.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import json
import logging
import re
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import zstandard
from polymarket_us.auth import create_auth_headers
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from ._config import HORIZONS, NS, Settings, polymarket_key
from ._history import slug
from ._store import lock, used_bytes

log = logging.getLogger("interplex")

ROTATE = 3600  # seconds a connection is kept
FLUSH = 5  # seconds of data a crash can lose
POLYMARKET_PATH = "/v1/ws/markets"
_SEQUENCE = re.compile(rb'"sequence_num":(\d+)')


class FeedError(RuntimeError):
    """The feed broke its own rules (lost message, refused subscription); reconnect."""


@dataclass(frozen=True)
class Feed:
    name: str
    url: str
    subscribe: Callable[[], list[dict]]
    headers: Callable[[], dict] = dict
    silence: float = 20  # seconds without a message that mean the connection is dead
    sequenced: bool = False  # messages carry a counter that must rise by one


def _polymarket_slugs(now: int | None = None) -> list[str]:
    """Windows that are open now or open before this connection is replaced, plus one to spare."""
    now = now or time.time_ns()
    out = []
    for horizon in ("5m", "15m"):
        step = HORIZONS[horizon] * NS
        first = now // step * step
        out += [slug("btc", horizon, w) for w in range(first, now + (ROTATE + 600) * NS, step)]
    return out


def _polymarket_subscribe() -> list[dict]:
    slugs = _polymarket_slugs()
    return [
        {"subscribe": {"requestId": kind, "subscriptionType": f"SUBSCRIPTION_TYPE_{kind}",
                       "marketSlugs": slugs}}
        for kind in ("MARKET_DATA", "TRADE")
    ]  # fmt: skip


def _coinbase(name: str, product: str) -> Feed:
    return Feed(name, "wss://advanced-trade-ws.coinbase.com", lambda: [
        {"type": "subscribe", "product_ids": [product], "channel": c}
        for c in ("level2", "market_trades", "heartbeats")
    ], sequenced=True)  # fmt: skip


def feeds() -> list[Feed]:
    """The exchanges, the perpetual, and Polymarket US when its key is set."""
    out = [
        _coinbase("coinbase", "BTC-USD"),
        _coinbase("coinbase-perp", "BIP-20DEC30-CDE"),
        Feed("kraken", "wss://ws.kraken.com/v2", lambda: [
            {"method": "subscribe",
             "params": {"channel": "book", "symbol": ["BTC/USD"], "depth": 100}},
            {"method": "subscribe",
             "params": {"channel": "trade", "symbol": ["BTC/USD"], "snapshot": False}},
        ]),
        Feed("bitstamp", "wss://ws.bitstamp.net", lambda: [
            {"event": "bts:subscribe", "data": {"channel": c}}
            for c in ("order_book_btcusd", "live_trades_btcusd")
        ]),
        Feed("gemini", "wss://api.gemini.com/v2/marketdata", lambda: [
            {"type": "subscribe", "subscriptions": [{"name": "l2", "symbols": ["BTCUSD"]}]}
        ]),
    ]  # fmt: skip
    if key := polymarket_key():
        out.append(Feed("polymarket", f"wss://api.polymarket.us{POLYMARKET_PATH}",
                        _polymarket_subscribe,
                        lambda: create_auth_headers(*key, "GET", POLYMARKET_PATH),
                        silence=60))  # fmt: skip
    return out


@dataclass
class Session:
    """One connection and its file."""

    feed: Feed
    root: Path
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    messages: int = 0

    async def run(self) -> None:
        async with connect(
            self.feed.url,
            additional_headers=self.feed.headers(),
            max_size=None,
            open_timeout=15,
            close_timeout=1,  # Polymarket US never answers a close; do not wait for it
        ) as ws:
            for request in self.feed.subscribe():
                await ws.send(json.dumps(request))
            start = dt.datetime.now(dt.UTC)
            path = self.root / self.feed.name / f"{start:%Y-%m-%d}" / f"{start:%H%M%S.%f}.zst"
            path.parent.mkdir(parents=True, exist_ok=True)
            expected, flushed = None, time.monotonic()
            with open(path, "xb") as raw, zstandard.ZstdCompressor(6).stream_writer(raw) as out:
                while True:
                    try:
                        message = await asyncio.wait_for(ws.recv(decode=False), self.feed.silence)
                    except TimeoutError:
                        raise FeedError(f"silent for {self.feed.silence:.0f} s") from None
                    out.write(b"%d\t%s\n" % (time.time_ns(), message.replace(b"\n", b" ")))
                    self.messages += 1
                    self.ready.set()
                    if self.feed.sequenced and (found := _SEQUENCE.search(message)):
                        number = int(found[1])
                        if expected is not None and number != expected:
                            raise FeedError(f"lost messages {expected} to {number - 1}")
                        expected = number + 1
                    if time.monotonic() - flushed > FLUSH:
                        out.flush(zstandard.FLUSH_BLOCK)
                        raw.flush()
                        flushed = time.monotonic()


async def _cancel(task: asyncio.Task | None) -> None:
    if task is not None:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task


async def keep(
    feed: Feed, root: Path, room: Callable[[], bool], rotate: float = ROTATE, retry: float = 1.0
) -> None:
    """Hold one feed open for good: replace it on schedule, reconnect with backoff on failure."""
    current: asyncio.Task | None = None
    backoff = retry
    try:
        while True:
            if not room():
                await _cancel(current)
                current = None
                log.error("%s: paused, no room left under the disk limit", feed.name)
                await asyncio.sleep(600)
                continue
            session = Session(feed, root)
            task = asyncio.create_task(session.run())
            waiter = asyncio.create_task(session.ready.wait())
            await asyncio.wait({task, waiter}, timeout=30, return_when=asyncio.FIRST_COMPLETED)
            waiter.cancel()
            if session.ready.is_set() and not task.done():
                await _cancel(current)
                current = task
                # Sleep to the next multiple of `rotate`, or until the connection fails.
                done, _ = await asyncio.wait({current}, timeout=rotate - time.time() % rotate)
                if not done:
                    backoff = retry
                    continue
                current = None
            elif not task.done():
                await _cancel(task)
            error = task.exception() if task.done() and not task.cancelled() else None
            if error and not isinstance(
                error, (FeedError, OSError, WebSocketException, TimeoutError)
            ):
                raise error
            if session.messages > 1000:
                backoff = retry
            log.warning("%s: %s; reconnecting in %.1f s", feed.name, error or "no answer", backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)
    finally:
        await _cancel(current)


def record(settings: Settings, seconds: float | None = None) -> None:
    """Record every feed until interrupted, or for `seconds`."""
    root = settings.root / "live"
    usage = {"at": 0.0, "ok": True}

    def room() -> bool:
        if time.monotonic() - usage["at"] > 300 or not usage["at"]:
            free = shutil.disk_usage(settings.root).free
            usage["ok"] = (
                free > settings.keep_free_bytes and used_bytes(settings.root) < settings.limit_bytes
            )
            usage["at"] = time.monotonic()
        return usage["ok"]

    async def run() -> None:
        chosen = feeds()
        log.info("recording %s", ", ".join(f.name for f in chosen))
        if all(f.name != "polymarket" for f in chosen):
            log.warning("no Polymarket US key set: recording the exchanges only")
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(seconds), asyncio.TaskGroup() as group:
                for feed in chosen:
                    group.create_task(keep(feed, root, room))

    with lock(settings.root, "record"):
        root.mkdir(parents=True, exist_ok=True)
        asyncio.run(run())
