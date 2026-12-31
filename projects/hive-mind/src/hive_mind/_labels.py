"""What to predict, and what the past alone says, in ticks and counted in book updates."""

from __future__ import annotations

import numpy as np

DOWN, FLAT, UP = 0, 1, 2


def smoothed_moves(mid: np.ndarray, k: int) -> dict[str, np.ndarray]:
    """Per state t, with `before` the mean mid of t-k..t and `after` that of t+1..t+k:

    `paper` = after - before (DeepLOB, eq. 4), `clean` = after - mid[t] (its eq. 3) and
    `past` = mid[t] - before, known at t. paper = clean + past, so the paper's label is partly
    known in advance. NaN where the session does not reach k states back or ahead.

    The paper divides by the price; within one product and month that only rescales the threshold.
    """
    n = len(mid)
    x = mid - mid[0]
    total = np.concatenate([[0.0], np.cumsum(x)])
    out = {name: np.full(n, np.nan) for name in ("paper", "clean", "past")}
    t = np.arange(k, n)
    out["past"][t] = x[t] - (total[t + 1] - total[t - k]) / (k + 1)
    t = np.arange(0, n - k)
    out["clean"][t] = (total[t + k + 1] - total[t + 1]) / k - x[t]
    out["paper"] = out["clean"] + out["past"]
    return out


def later_moves(mid: np.ndarray, ts: np.ndarray, rows: np.ndarray, k: int, delay: int) -> np.ndarray:
    """Mid change from `delay` ns after each row's time to k updates after the row.

    Zero if the delay outlasts the k updates, NaN if the session ends first.
    """
    begin = np.searchsorted(ts, ts[rows] + delay, side="right") - 1
    end = rows + k
    ok = end < len(mid)
    move = np.full(len(rows), np.nan)
    move[ok] = mid[np.maximum(end[ok], begin[ok])] - mid[begin[ok]]
    return move


def flat_threshold(moves: np.ndarray) -> float:
    """The size of move below which a third of `moves` fall, so the classes come out balanced."""
    return float(np.nanquantile(np.abs(moves), 1 / 3))


def classes(moves: np.ndarray, threshold: float) -> np.ndarray:
    """DOWN, FLAT or UP; -1 where the move is unknown."""
    label = np.where(moves > threshold, UP, np.where(moves < -threshold, DOWN, FLAT))
    return np.where(np.isnan(moves), -1, label)
