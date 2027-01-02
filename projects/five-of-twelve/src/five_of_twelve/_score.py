"""Fees, log loss, and profit with an honest error bar."""

from __future__ import annotations

from typing import NamedTuple

import numpy as np

API_FEE = 0.0695  # taker coefficient of Polymarket US API orders (docs, January 2027)
APP_FEE = 0.11  # highest taker coefficient, charged in the app


def fee(price, rate: float = API_FEE):
    """Taker fee per contract, before the exchange rounds the order's total to a cent."""
    return rate * price * (1 - price)


def log_loss(prob, up) -> np.ndarray:
    p = np.clip(prob, 0.005, 0.995)
    return -np.where(up, np.log(p), np.log(1 - p))


class Result(NamedTuple):
    trades: int
    windows: int
    mean: float  # profit per contract, dollars
    low: float  # 95% interval
    high: float


def taker(prob, bid, ask, up, window, *, edge: float = 0.0, rate: float = API_FEE) -> Result:
    """Buy Up at the ask, or Down at the bid, when `prob` beats the price by the fee plus `edge`.

    One contract a trade. The interval is clustered by window, whose trades share one outcome.
    """
    up = np.asarray(up, float)
    with np.errstate(invalid="ignore"):
        long = (prob - ask - fee(ask, rate) > edge) & (ask < 1)
        short = (bid - prob - fee(bid, rate) > edge) & (bid > 0)
    profit = np.where(long, up - ask - fee(ask, rate), bid - up - fee(bid, rate))
    chosen = long | short
    return summary(profit[chosen], np.asarray(window)[chosen])


def summary(profit: np.ndarray, window: np.ndarray, size: np.ndarray | None = None) -> Result:
    """Mean profit per trade, or per contract when `size` is given, clustered by window."""
    n = len(profit)
    if n == 0:
        return Result(0, 0, np.nan, np.nan, np.nan)
    size = np.ones(n) if size is None else size
    _, group = np.unique(window, return_inverse=True)
    mean = profit.sum() / size.sum()
    clusters = np.bincount(group, profit - mean * size)
    k = len(clusters)
    half = 1.96 * np.sqrt((clusters**2).sum() * k / (k - 1)) / size.sum() if k > 1 else np.nan
    return Result(n, k, mean, mean - half, mean + half)
