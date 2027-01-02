"""The recorder against a local WebSocket server, and the replay against a slow reference."""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import json
import plistlib
from pathlib import Path

import interplex as ix
import numpy as np
import pytest
import zstandard
from interplex._config import NS
from interplex._job import build_plist
from interplex._live import DEPTH_LIMIT, _book_updates, read_lines
from interplex._record import Feed, _polymarket_slugs, keep
from websockets.asyncio.server import serve

DAY = dt.date(2026, 12, 1)
T0 = (DAY - dt.date(1970, 1, 1)).days * 86_400 * NS
LEVELS = 60


def write(settings, feed, start, rows):
    when = dt.datetime.fromtimestamp(start // NS, dt.UTC)
    path = settings.root / "live" / feed / f"{when:%Y-%m-%d}" / f"{when:%H%M%S}.000000.zst"
    path.parent.mkdir(parents=True, exist_ok=True)
    body = b"".join(
        b"%d\t%s\n" % (t, json.dumps(m, separators=(",", ":")).encode()) for t, m in rows
    )
    path.write_bytes(zstandard.compress(body))
    return path


def encode(feed, kind, bids, asks):
    """A book message in the feed's own format."""
    if feed.startswith("coinbase"):
        updates = [{"side": s, "price_level": str(p), "new_quantity": str(q)}
                   for s, side in (("bid", bids), ("offer", asks)) for p, q in side]  # fmt: skip
        return {"channel": "l2_data", "events": [{"type": kind, "updates": updates}]}
    if feed == "kraken":
        sides = {
            n: [{"price": p, "qty": q} for p, q in s] for n, s in (("bids", bids), ("asks", asks))
        }
        return {"channel": "book", "type": kind, "data": [sides]}
    if feed == "bitstamp":
        sides = {n: [[str(p), str(q)] for p, q in s] for n, s in (("bids", bids), ("asks", asks))}
        return {"event": "data", "channel": "order_book_btcusd", "data": sides}
    changes = [[s, str(p), str(q)] for s, side in (("buy", bids), ("sell", asks)) for p, q in side]
    return {"type": "l2_updates", "changes": changes}


def random_day(feed, rng, start, n=300):
    """Messages about a book around 50,000 that drifts; Bitstamp repeats the whole book."""
    rows, t, mid = [], start, 50_000.0
    full = lambda m: ([(round(m - 1 - k, 2), 1.0 + k) for k in range(LEVELS)],  # noqa: E731
                      [(round(m + 1 + k, 2), 1.0 + k) for k in range(LEVELS)])  # fmt: skip
    rows.append((t, encode(feed, "snapshot", *full(mid))))
    for _ in range(n):
        t += int(rng.integers(1, 200)) * 1_000_000
        if feed == "bitstamp":
            mid += float(rng.integers(-3, 4))
            rows.append((t, encode(feed, "update", *full(mid))))
            continue
        sides = ([], [])
        for _ in range(int(rng.integers(1, 6))):
            side, away = int(rng.integers(2)), int(rng.integers(1, LEVELS + 50))
            price = round(mid + (away if side else -away), 2)
            sides[side].append((price, float(rng.choice([0.0, 0.5, 2.0, 7.0]))))
        rows.append((t, encode(feed, "update", *sides)))
    return rows


def reference(feed, rows, grid, depth):
    """Dictionaries, sorted from scratch at every grid time."""
    price, size = np.full((len(grid), 2, depth), np.nan), np.zeros((len(grid), 2, depth))
    book, i = ({}, {}), 0
    for g, at in enumerate(grid):
        while i < len(rows) and rows[i][0] <= at:
            for side, p, q in _book_updates(
                feed, json.dumps(rows[i][1], separators=(",", ":")).encode()
            ):
                if side == 2:
                    book = ({}, {})
                elif q > 0:
                    book[side][p] = q
                else:
                    book[side].pop(p, None)
            if limit := DEPTH_LIMIT.get(feed):
                book = tuple(
                    dict(sorted(b.items(), reverse=s == 0)[:limit]) for s, b in enumerate(book)
                )
            i += 1
        for s in range(2):
            for d, (p, q) in enumerate(sorted(book[s].items(), reverse=s == 0)[:depth]):
                price[g, s, d], size[g, s, d] = p, q
    return price, size


@pytest.mark.parametrize("feed", ix.EXCHANGES + ix.PERPETUALS)
def test_replay_matches_the_reference(tmp_path, feed):
    settings, rng = ix.Settings(root=tmp_path), np.random.default_rng(3)
    rows = random_day(feed, rng, T0 + 3600 * NS)
    write(settings, feed, T0 + 3600 * NS, rows)
    books = ix.load_books(feed, T0 + 3600 * NS, T0 + 3625 * NS, depth=5, settings=settings)
    price, size = reference(feed, rows, books.ts, 5)
    np.testing.assert_allclose(books.price, price)
    np.testing.assert_allclose(books.size, size)


def test_a_book_is_never_seen_before_it_was_received(tmp_path):
    settings, t = ix.Settings(root=tmp_path), T0 + 3600 * NS
    write(settings, "kraken", t, [
        (t, encode("kraken", "snapshot", [(100.0, 1)], [(101.0, 1)])),
        (t + 250_000_000, encode("kraken", "update", [(100.5, 1)], [])),
    ])  # fmt: skip
    books = ix.load_books("kraken", t - NS, t + 2 * NS, depth=1, settings=settings)
    seen = dict(zip((books.ts - t) // 100_000_000, books.price[:, 0, 0]))
    assert np.isnan(seen[-1]) and seen[0] == 100 and seen[2] == 100 and seen[3] == 100.5
    assert books.age[books.ts == t + 300_000_000] == 50_000_000
    assert books.age[0] == -1


def test_overlapping_connections_join_without_a_gap(tmp_path):
    settings, t = ix.Settings(root=tmp_path), T0 + 3600 * NS
    old = [
        (t + k * NS, encode("kraken", "snapshot", [(100.0, 1)], [(101.0, 1)])) for k in range(20)
    ]
    new = [
        (t + k * NS, encode("kraken", "snapshot", [(200.0, 1)], [(201.0, 1)]))
        for k in range(18, 40)
    ]
    write(settings, "kraken", t, old)
    write(settings, "kraken", t + 18 * NS, new)
    books = ix.load_books("kraken", t, t + 30 * NS, depth=1, every=NS, settings=settings)
    assert books.price[:, 0, 0].tolist() == [100.0] * 18 + [200.0] * 12
    assert ix.gaps("kraken", t, t + 30 * NS, settings=settings).is_empty()
    found = ix.gaps("kraken", t - 10 * NS, t + 60 * NS, settings=settings)
    assert found.rows() == [(t - 10 * NS, t), (t + 39 * NS, t + 60 * NS)]


def test_trades_are_taker_signed_and_not_repeated(tmp_path):
    settings, t = ix.Settings(root=tmp_path), T0 + 3600 * NS
    trade = {"trade_id": "7", "price": "100", "size": "2", "side": "BUY",
             "time": "2026-12-01T00:59:59.9Z"}  # fmt: skip
    message = {"channel": "market_trades", "events": [{"type": "update", "trades": [trade]}]}
    write(settings, "coinbase", t, [(t, message)])
    write(settings, "coinbase", t + NS, [(t + NS, message)])
    got = ix.load_trades("coinbase", t, t + 5 * NS, settings=settings)
    assert got.rows() == [(t, t - 100_000_000, 100.0, 2.0, -1)]  # a resting buy was hit


def test_perpetual_is_its_own_feed_with_sizes_in_btc(tmp_path):
    settings, t = ix.Settings(root=tmp_path), T0 + 3600 * NS
    trade = {"trade_id": "7", "price": "100", "size": "9", "side": "SELL",
             "time": "2026-12-01T01:00:00Z"}  # fmt: skip
    write(settings, "coinbase", t, [
        (t, encode("coinbase", "snapshot", [(90.0, 1)], [(91.0, 1)])),
    ])  # fmt: skip
    write(settings, "coinbase-perp", t, [
        (t, encode("coinbase", "snapshot", [(100.0, 250)], [(105.0, 30)])),
        (t, {"channel": "market_trades", "events": [{"type": "update", "trades": [trade]}]}),
    ])  # fmt: skip
    book = ix.load_books("coinbase-perp", t, t + NS, depth=1, settings=settings)
    assert book.price[0, :, 0].tolist() == [100, 105] and book.size[0, :, 0].tolist() == [2.5, 0.3]
    spot = ix.load_books("coinbase", t, t + NS, depth=1, settings=settings)
    assert spot.price[0, :, 0].tolist() == [90, 91]
    got = ix.load_trades("coinbase-perp", t, t + NS, settings=settings)
    assert got.rows() == [(t, t, 100.0, 0.09, 1)]  # a resting sale was lifted


def contract(slug, bids, offers):
    sides = {
        n: [{"px": {"value": f"{p:.4f}", "currency": "USD"}, "qty": f"{q:.4f}"} for p, q in s]
        for n, s in (("bids", bids), ("offers", offers))
    }
    return {"requestId": "MARKET_DATA", "subscriptionType": "SUBSCRIPTION_TYPE_MARKET_DATA",
            "marketData": {"marketSlug": slug, **sides}}  # fmt: skip


def test_contract_book_follows_the_open_window(tmp_path):
    settings, t = ix.Settings(root=tmp_path), T0 + 3600 * NS
    first, second, quarter = ("cpc-btc-updown-5m-2026-12-01-0100z",
                              "cpc-btc-updown-5m-2026-12-01-0105z",
                              "cpc-btc-updown-15m-2026-12-01-0100z")  # fmt: skip
    roll = t + 300 * NS
    write(settings, "polymarket", t, [
        (t + NS, contract(first, [(0.50, 5), (0.49, 7)], [(0.52, 3)])),
        (t + 2 * NS, contract(quarter, [(0.30, 1)], [(0.31, 1)])),
        (t + 3 * NS, contract(first, [(0.99, 9)], [])),  # nobody offers once the outcome is clear
        (roll + NS, contract(first, [(0.98, 9)], [])),  # late news of a closed window
        (roll + 2 * NS, contract(second, [(0.40, 1)], [(0.42, 2)])),
    ])  # fmt: skip
    books = ix.load_books("polymarket-5m", t, roll + 4 * NS, every=NS, depth=2, settings=settings)
    at = lambda s: books.price[s, :, 0].tolist()  # noqa: E731
    assert np.isnan(at(0)).all() and at(1) == [0.50, 0.52] and at(2) == [0.50, 0.52]
    assert books.size[1].tolist() == [[5, 7], [3, 0]]
    assert at(299)[0] == 0.99 and np.isnan(at(299)[1]) and books.age[299] == 296 * NS
    assert (books.age[300:302] == -1).all() and np.isnan(books.price[300:302]).all()
    assert at(302) == [0.40, 0.42]
    other = ix.load_books("polymarket-15m", t, t + 9 * NS, every=NS, depth=1, settings=settings)
    # Any later message shows the connection was alive, so the quiet book still stood.
    assert other.price[3, :, 0].tolist() == [0.30, 0.31] and other.age[4] == -1


def test_contract_trades_carry_their_window(tmp_path):
    settings, t = ix.Settings(root=tmp_path), T0 + 3600 * NS
    trade = {"marketSlug": "cpc-btc-updown-5m-2026-12-01-0100z", "price": {"value": "0.8600"},
             "quantity": {"value": "3.1900"}, "tradeTime": "2026-12-01T01:00:01.5Z",
             "maker": {"side": "ORDER_SIDE_BUY"}, "taker": {"side": "ORDER_SIDE_SELL"},
             "id": "A", "state": "TRADE_STATE_NEW"}  # fmt: skip
    write(settings, "polymarket", t, [(t + 2 * NS, {"requestId": "TRADE", "trade": trade})])
    got = ix.load_trades("polymarket-5m", t, t + 5 * NS, settings=settings)
    assert got.rows() == [(t + 2 * NS, t + 1_500_000_000, 0.86, 3.19, -1, t)]
    assert ix.load_trades("polymarket-15m", t, t + 5 * NS, settings=settings).is_empty()


def test_an_unknown_feed_is_refused(tmp_path):
    with pytest.raises(ValueError, match="polymarket-5m"):
        ix.load_books("polymarket", T0, T0 + NS, settings=ix.Settings(root=tmp_path))


def test_a_truncated_file_is_read_up_to_the_cut(tmp_path):
    settings, t = ix.Settings(root=tmp_path), T0
    rows = random_day("kraken", np.random.default_rng(1), t, 2000)
    path = write(settings, "kraken", t, rows)
    path.write_bytes(path.read_bytes()[:-400])
    assert 0 < sum(1 for _ in read_lines(path)) <= len(rows)


def run_recorder(tmp_path, script, seconds, rotate=3600.0):
    """Record a local feed whose n-th connection runs `script(n, socket)`."""
    count = 0

    async def handler(socket):
        nonlocal count
        count += 1
        await script(count, socket)

    async def main():
        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            feed = Feed("fake", f"ws://127.0.0.1:{port}", lambda: [{"hello": 1}],
                        silence=0.2, sequenced=True)  # fmt: skip
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(seconds):
                    await keep(feed, tmp_path, lambda: True, rotate=rotate, retry=0.05)

    asyncio.run(main())
    files = sorted((tmp_path / "fake").rglob("*.zst"))
    return count, [[json.loads(m) for _, m in read_lines(p)] for p in files]


async def count_up(socket, skip=None, stop=10_000):
    for n in range(stop):
        if n != skip:
            await socket.send(json.dumps({"sequence_num": n}, separators=(",", ":")))
        await asyncio.sleep(0.01)


def test_recorder_reconnects_after_a_lost_message(tmp_path):
    async def script(n, socket):
        await count_up(socket, skip=5 if n == 1 else None)

    connections, files = run_recorder(tmp_path, script, 0.8)
    assert connections == 2
    # The message that revealed the loss is kept: raw data is never dropped.
    assert [m["sequence_num"] for m in files[0]] == [0, 1, 2, 3, 4, 6]
    assert len(files[1]) > 20


def test_recorder_reconnects_after_silence_and_disconnect(tmp_path):
    async def script(n, socket):
        await count_up(socket, stop=3 if n <= 2 else 10_000)
        if n == 2:
            await asyncio.sleep(0.6)  # connected but silent

    connections, files = run_recorder(tmp_path, script, 1.2)
    assert connections == 3
    assert [len(f) for f in files[:2]] == [3, 3] and len(files[2]) > 10


def test_rotation_overlaps_connections(tmp_path):
    live, most = 0, 0

    async def script(_n, socket):
        nonlocal live, most
        live += 1
        most = max(most, live)
        try:
            await count_up(socket)
        finally:
            live -= 1

    connections, files = run_recorder(tmp_path, script, 1.4, rotate=0.5)
    assert connections >= 3 and len(files) == connections
    assert most == 2


def test_polymarket_subscription_covers_the_hour():
    slugs = _polymarket_slugs(T0 + 3601 * NS)
    assert slugs[0] == "cpc-btc-updown-5m-2026-12-01-0100z"
    assert "cpc-btc-updown-5m-2026-12-01-0205z" in slugs
    assert "cpc-btc-updown-15m-2026-12-01-0200z" in slugs
    assert len(slugs) < 100  # the exchange's limit per subscription


def test_job_restarts_itself_and_holds_no_key(monkeypatch):
    monkeypatch.setenv("LOCUTUS_DATA_ROOT", "/data")
    monkeypatch.setenv("POLYMARKET_SECRET_KEY", "do-not-store")
    body = build_plist(Path("/tools/interplex"))
    job = plistlib.loads(body)
    assert job["ProgramArguments"][-2:] == ["/tools/interplex", "record"] and job["KeepAlive"]
    assert job["EnvironmentVariables"]["LOCUTUS_DATA_ROOT"] == "/data"
    assert b"do-not-store" not in body
