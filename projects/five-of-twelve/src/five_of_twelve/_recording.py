"""Recorded days as a strategy may see them: everything on one grid, nothing before it was received."""

from __future__ import annotations

from dataclasses import dataclass, replace

import interplex as ix
import numpy as np
import polars as pl

NS = 1_000_000_000
INDEX_LAG = 2 * NS  # the public index shows a value up to 2 s after its stamp
OPENING = 2 * NS  # a window's first book may take this long
STALE = 5 * NS  # an older book means the recording has a hole


@dataclass(frozen=True)
class Market:
    """What was known at each grid time. It holds no outcome: a strategy cannot read one."""

    ts: np.ndarray  # (n,) grid times, ns
    window: np.ndarray  # (n,) start of the open window
    left: np.ndarray  # (n,) seconds to its close
    strike: np.ndarray  # (n,) NaN until the index has shown it, about a second after the open
    avg: np.ndarray  # (n,) latest settlement average shown by the index
    book: ix.Books  # the contract, in prices of Up
    spot: dict[str, ix.Books]  # other feeds by name
    flow: dict[
        str, np.ndarray
    ]  # (n, 2) bought and sold by takers since the last grid time, by feed

    def head(self, n: int) -> Market:
        """The first `n` rows, as if the recording had stopped there."""
        cut = lambda books: ix.Books(*(a[:n] for a in books))  # noqa: E731
        return replace(
            self,
            **{k: getattr(self, k)[:n] for k in ("ts", "window", "left", "strike", "avg")},
            book=cut(self.book),
            spot={k: cut(b) for k, b in self.spot.items()},
            flow={k: f[:n] for k, f in self.flow.items()},
        )


@dataclass(frozen=True)
class Recording:
    """A market, and what only the simulator may use."""

    market: Market
    trades: pl.DataFrame  # the contract's trades: `ts_recv, price, size, side`
    outcomes: pl.DataFrame  # `window, up` of the windows recorded without a hole


def _flow(ts: np.ndarray, trades: pl.DataFrame) -> np.ndarray:
    out = np.zeros((len(ts) + 1, 2))
    row = np.searchsorted(ts, trades["ts_recv"].to_numpy())  # first grid time at or after it
    np.add.at(out, (row, (trades["side"].to_numpy() < 0).astype(int)), trades["size"].to_numpy())
    return out[:-1]


def load_recording(
    start: int,
    end: int,
    *,
    horizon: str = "5m",
    feeds: tuple[str, ...] = ix.EXCHANGES + ix.PERPETUALS,
    every: int = 100_000_000,
    depth: int = 10,
    settings: ix.Settings | None = None,
) -> Recording:
    """Windows of [start, end), two ns times on window boundaries.

    Outcomes need the day's index: `interplex backfill index` has it once the UTC day is over.
    """
    step, contract = ix.HORIZONS[horizon] * NS, f"polymarket-{horizon}"
    if start % step or end % step:
        raise ValueError(f"start and end must be boundaries of {horizon} windows")
    args = {"settings": settings}
    book = ix.load_books(contract, start, end, every=every, depth=depth, **args)
    ts, window = book.ts, book.ts // step * step

    index = ix.load_index("btc", start - 60 * NS, end, **args).filter("fresh")
    shown = np.full((end - start) // NS + 60, np.nan)  # one value a second from start - 60 s
    shown[(index["ts"].to_numpy() - start) // NS + 60] = index["avg"].to_numpy()
    second = (ts - INDEX_LAG - start) // NS + 60
    strike_second = (window - start) // NS + 59
    strike = np.where(second >= strike_second, shown[strike_second], np.nan)

    trades = ix.load_trades(contract, start, end, **args)
    tapes = {f: ix.load_trades(f, start, end, **args) for f in feeds} | {contract: trades}
    market = Market(
        ts=ts, window=window, left=(window + step - ts) / NS, strike=strike, avg=shown[second],
        book=book, spot={f: ix.load_books(f, start, end, every=every, depth=depth, **args)
                         for f in feeds},
        flow={f: _flow(ts, t) for f, t in tapes.items()},
    )  # fmt: skip

    hole = ((book.age < 0) | (book.age > STALE)) & (ts - window > OPENING)
    outcomes = (
        ix.load_windows("btc", horizon, start, end, **args)
        .select("window", "up")
        .filter(~pl.col("window").is_in(np.unique(window[hole]).tolist()))
    )
    # A trade belongs to the window it names; one that arrives after the close changes nothing.
    own = trades.filter(pl.col("ts_recv") // step * step == pl.col("window"))
    return Recording(market, own.select("ts_recv", "price", "size", "side"), outcomes)
