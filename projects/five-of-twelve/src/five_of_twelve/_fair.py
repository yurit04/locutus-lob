"""Fair probability of Up, from the index and its settlement average.

A(t) is the mean of the 60 one-second index prices in (t - 60 s, t]; a window pays Up when A just
before its close is at least A just before its open (the strike). All arrays here hold one value a
second.
"""

from __future__ import annotations

import numba as nb
import numpy as np
from scipy.special import ndtr

SPAN = 60  # prices in the settlement average
MEMORY = 7200  # seconds of average used to recover the index


@nb.njit(cache=True)
def recover_index(avg: np.ndarray, i: int, out: np.ndarray) -> None:
    """Fill `out` (60 values) with the index at seconds i-59..i, using only avg[i-7199 .. i].

    A(t) - A(t-1) = (x(t) - x(t-60)) / 60 gives every change over 60 s exactly. What is missing is one
    constant per second of the minute; the smoothest path fixes those, and A(i) fixes the level.
    """
    first = i - MEMORY + 1
    total = np.zeros(SPAN)  # x(t) - constant, latest value per phase
    last = 0.0
    step = np.zeros(SPAN)  # mean jump between neighbouring phases that the constants must cancel
    count = np.zeros(SPAN)
    for j in range(MEMORY):
        phase = j % SPAN
        if j >= SPAN:
            total[phase] += SPAN * (avg[first + j] - avg[first + j - 1])
            step[phase] -= total[phase] - last
            count[phase] += 1
        last = total[phase]
    step /= count
    step -= step.mean()
    level = 0.0
    for phase in range(SPAN):  # MEMORY is a multiple of SPAN, so phase 59 is second i
        level += step[phase]
        out[phase] = level + total[phase]
    out += avg[i] - out.mean()


def variance(avg: np.ndarray) -> np.ndarray:
    """Index variance per second seen in the 60-second change that ends at each second."""
    out = np.full(len(avg), np.nan)
    out[1:] = (SPAN * np.diff(avg)) ** 2 / SPAN
    return out


def settle_moments(path: np.ndarray, left: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(mean, variance factor) of the settlement average, `left` seconds before the close stamp.

    `path` (n, 60) holds the last 60 index values. The variance is factor x variance per second. Inside
    the last minute the prices already in the average are fixed, and only the rest can move.
    """
    left = np.asarray(left)
    now = path[:, -1]
    fixed = np.clip(SPAN - left, 0, SPAN)
    from_end = np.arange(SPAN)[::-1]
    known = np.where(from_end < fixed[:, None], path, 0).sum(1)
    mean = (known + (SPAN - fixed) * now) / SPAN
    n = np.minimum(left, SPAN).astype(float)  # prices still to come
    # Their sum is a sum of n partial sums: variance n(n+1)(2n+1)/6, plus the wait before the first.
    factor = (n * (n + 1) * (2 * n + 1) / 6 + n**2 * np.maximum(left - SPAN, 0)) / SPAN**2
    return mean, factor


def prob_up(path, strike, left, var) -> np.ndarray:
    """Probability that the settlement average ends at or above the strike, without drift."""
    mean, factor = settle_moments(path, left)
    sd = np.sqrt(factor * var)
    with np.errstate(divide="ignore", invalid="ignore"):
        z = (mean - strike) / sd
    return np.where(sd > 0, ndtr(z), (mean >= strike).astype(float))
