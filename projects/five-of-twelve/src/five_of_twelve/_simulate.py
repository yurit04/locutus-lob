"""Orders against recorded books, with delay, queues and fees. One code path for tests and paper trading.

A strategy is a function from a `Market` to orders (`take` and `rest`). Where the truth cannot be
known from the recording, the simulator takes the answer that is worse for us:

- an order or a cancellation acts `delay` seconds after the row that decided it, rounded up to the grid;
- a taker gets displayed size only, and size it has taken does not come back for it in that window;
- a resting order joins the end of the queue, and only trades move the queue, never cancellations;
- a resting order the market moves through is filled whole, which is when a fill hurts;
- a resting order that would trade on arrival, or whose queue is out of sight, is refused.

Our own orders do not change what others do. That is fair for small sizes only.
"""

from __future__ import annotations

from collections.abc import Callable

import numba as nb
import numpy as np
import polars as pl

from ._recording import NS, Market, Recording
from ._score import API_FEE, Result, summary

ORDERS = {"row": pl.Int64, "side": pl.Int64, "price": pl.Float64, "size": pl.Float64,
          "until": pl.Int64}  # fmt: skip
IMMEDIATE = -1

Strategy = Callable[[Market], pl.DataFrame]


class LookAheadError(ValueError):
    """The strategy's orders depend on what came after them."""


def _orders(row, side, price, size, until) -> pl.DataFrame:
    row = np.asarray(row, np.int64)
    columns = {"row": row, "side": side, "price": price, "size": size, "until": until}
    wide = {k: np.broadcast_to(np.asarray(v), row.shape) for k, v in columns.items()}
    return pl.DataFrame(wide).cast(ORDERS)


def take(row, side, limit, size) -> pl.DataFrame:
    """Trade at once, at `limit` or better. Side +1 buys Up; -1 sells Up, which is buying Down."""
    return _orders(row, side, limit, size, IMMEDIATE)


def rest(row, side, price, size, until) -> pl.DataFrame:
    """Wait at `price`, never taking, until the order is cancelled at row `until` or the close."""
    return _orders(row, side, price, size, until)


def _decided(orders: pl.DataFrame, n: int) -> pl.DataFrame:
    """What the first `n` rows had settled: the orders, and whether they were still waiting."""
    kept = orders.select(list(ORDERS)).cast(ORDERS).filter(pl.col("row") < n)
    return kept.with_columns(pl.col("until").clip(upper_bound=n)).sort(list(ORDERS))


def check_causal(strategy: Strategy, market: Market, orders: pl.DataFrame, cuts: int = 5) -> None:
    """Stop the recording right after some orders: everything decided by then must stay the same.

    It samples `cuts` orders, so it catches a habit of looking ahead, not one rare slip.
    """
    if orders.is_empty():
        return
    rows = np.unique(orders["row"].to_numpy())
    for row in np.random.default_rng(0).choice(rows, min(cuts, len(rows)), replace=False):
        n = int(row) + 1
        if not _decided(orders, n).equals(_decided(strategy(market.head(n)), n)):
            raise LookAheadError(f"orders up to row {row} change when later data is removed")


@nb.njit(cache=True)
def _match(window, price, size, trade_row, trade_price, trade_size, trade_side,
           arrive, leave, belongs, side, limit, want, immediate):  # fmt: skip
    """(filled, value, value x (1 - price) of taken size) per order.

    Prices are cents, -1 for a missing level. Orders come sorted by arrival. `trade_row` is the first
    row at or after the trade, so trades of row j happened before the book of row j.
    """
    n, levels = len(window), price.shape[2]
    filled, value, base = np.zeros(len(want)), np.zeros(len(want)), np.zeros(len(want))
    ahead = np.zeros(len(want))
    taken = np.zeros((2, 101))
    live = np.empty(len(want), np.int64)
    alive, t, o = 0, 0, 0
    for j in range(n):
        while t < len(trade_row) and trade_row[t] <= j:
            left = trade_size[t] if alive else 0.0
            hit = 1 if trade_side[t] < 0 else -1  # a taker who sells fills those who buy
            for better in (True, False):
                for a in range(alive):
                    k = live[a]
                    if left <= 0 or side[k] != hit or filled[k] >= want[k]:
                        continue
                    gain = (limit[k] - trade_price[t]) * hit
                    if better and gain > 0:
                        got = min(want[k] - filled[k], left)
                    elif not better and gain == 0:
                        got = min(want[k] - filled[k], max(left - ahead[k], 0.0))
                        ahead[k] = max(ahead[k] - left, 0.0)
                    else:
                        continue
                    filled[k] += got
                    value[k] += got * limit[k] / 100
                    left -= got
            t += 1
        if j and window[j] != window[j - 1]:
            alive = 0
            taken[:] = 0
        keep = 0
        for a in range(alive):
            k = live[a]
            opposite = price[j, 1 if side[k] > 0 else 0, 0]
            if opposite >= 0 and (opposite - limit[k]) * side[k] <= 0:
                value[k] += (want[k] - filled[k]) * limit[k] / 100
                filled[k] = want[k]
            if filled[k] < want[k] and leave[k] > j:
                live[keep] = k
                keep += 1
        alive = keep
        while o < len(want) and arrive[o] <= j:
            k, o = o, o + 1
            if belongs[k] != window[j]:
                continue
            against, own = (1, 0) if side[k] > 0 else (0, 1)
            if immediate[k]:
                for d in range(levels):
                    p = price[j, against, d]
                    if p < 0 or (p - limit[k]) * side[k] > 0 or filled[k] >= want[k]:
                        break
                    got = min(
                        want[k] - filled[k], max(size[j, against, d] - taken[against, p], 0.0)
                    )
                    taken[against, p] += got
                    filled[k] += got
                    value[k] += got * p / 100
                    base[k] += got * p / 100 * (1 - p / 100)
                continue
            best = price[j, against, 0]
            crosses = best >= 0 and (best - limit[k]) * side[k] <= 0
            empty = best < 0 and price[j, own, 0] < 0
            deepest = price[j, own, levels - 1]
            unseen = deepest >= 0 and (deepest - limit[k]) * side[k] > 0
            if crosses or empty or unseen or leave[k] <= j:
                continue
            for d in range(levels):
                if price[j, own, d] == limit[k]:
                    ahead[k] = size[j, own, d]
            live[alive] = k
            alive += 1
    return filled, value, base


def simulate(recording: Recording, strategy: Strategy, *, delay: float = 1.0) -> pl.DataFrame:
    """One row per order: `window, ts, side, price, size, until`, and what became of it.

    `filled` contracts for `value` dollars, `up` the outcome, `gross` the profit at settlement before
    fees, `fee_base` what a taker's fee is proportional to. Orders in windows with a hole in the
    recording, or without an outcome, are left out.
    """
    market = recording.market
    orders = strategy(market).select(list(ORDERS)).cast(ORDERS)
    _validate(orders, market)
    check_causal(strategy, market, orders)
    every = int(market.ts[1] - market.ts[0])
    lag = -int(-delay * NS // every)
    if lag < 1:
        raise ValueError("delay must be positive")

    orders = (
        orders.with_columns(
            window=pl.Series(market.window[orders["row"].to_numpy()], dtype=pl.Int64),
            ts=pl.Series(market.ts[orders["row"].to_numpy()], dtype=pl.Int64),
        )
        .join(recording.outcomes, on="window")
        .sort("row", maintain_order=True)
    )
    row, until = orders["row"].to_numpy(), orders["until"].to_numpy()
    trades = recording.trades.sort("ts_recv", maintain_order=True)
    cents = np.nan_to_num(np.round(market.book.price * 100), nan=-1).astype(np.int64)
    filled, value, base = _match(
        market.window, cents, market.book.size,
        np.searchsorted(market.ts, trades["ts_recv"].to_numpy()),
        np.round(trades["price"].to_numpy() * 100).astype(np.int64),
        trades["size"].to_numpy(), trades["side"].to_numpy().astype(np.int64),
        row + lag, until + lag, orders["window"].to_numpy(), orders["side"].to_numpy(),
        np.round(orders["price"].to_numpy() * 100).astype(np.int64), orders["size"].to_numpy(),
        until == IMMEDIATE,
    )  # fmt: skip
    return orders.with_columns(
        filled=pl.Series(filled), value=pl.Series(value), fee_base=pl.Series(base)
    ).with_columns(
        gross=pl.col("side") * (pl.col("up").cast(pl.Float64) * pl.col("filled") - pl.col("value"))
    )


def _validate(orders: pl.DataFrame, market: Market) -> None:
    cents = pl.col("price") * 100
    checks = {
        "row outside the recording": ~pl.col("row").is_between(0, len(market.ts) - 1),
        "side must be +1 or -1": ~pl.col("side").is_in([1, -1]),
        "price must be 1 to 99 whole cents": ~(
            cents.is_between(0.99, 99.01) & ((cents - cents.round()).abs() < 1e-6)
        ),
        "size must be positive": ~((pl.col("size") > 0) & pl.col("size").is_finite()),
        "until must come after row": (pl.col("until") != IMMEDIATE)
        & (pl.col("until") <= pl.col("row")),
    }
    for message, wrong in checks.items():
        if orders.select(wrong.fill_null(True).any()).item():
            raise ValueError(message)


def evaluate(results: pl.DataFrame, rate: float = API_FEE) -> Result:
    """Profit per contract after fees, with an interval clustered by window.

    The fee of each order is rounded up to a cent, so very small orders look expensive, as they are.
    """
    done = results.filter(pl.col("filled") > 0)
    fee = np.ceil(done["fee_base"].to_numpy() * rate * 100 - 1e-9) / 100
    return summary(done["gross"].to_numpy() - fee, done["window"].to_numpy(),
                   done["filled"].to_numpy())  # fmt: skip
