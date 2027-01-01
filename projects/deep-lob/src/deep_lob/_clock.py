"""The same targets over fixed lengths of clock time. Only the regressions use them.

The files have the layout of the main dataset, under `<root>/clock`, so `load_split` and `scales` read them with
`on_clock(cfg)` in place of `cfg` and a name such as "2s" in place of the number of updates.
"""

from __future__ import annotations

import dataclasses
import datetime as dt

import numpy as np

from ._config import Config
from ._dataset import features, path, sampled_rows, save, session_book

CLOCK_SECONDS = (0.1, 0.5, 2, 10, 15, 60)


def on_clock(cfg: Config) -> Config:
    return dataclasses.replace(cfg, root=cfg.root / "clock")


def clock_moves(mid: np.ndarray, ts: np.ndarray, rows: np.ndarray, seconds: float) -> dict[str, np.ndarray]:
    """`smoothed_moves` with time-weighted averages over `seconds` before and after each row's time.

    NaN where the session does not reach that far back or ahead.
    """
    span, x, t = round(seconds * 1e9), mid - mid[0], ts - ts[0]
    total = np.concatenate([[0.0], np.cumsum(x[:-1] * np.diff(t))])

    def integral(at):  # of the mid, from the first state to `at`
        last = np.maximum(np.searchsorted(t, at, side="right") - 1, 0)
        return total[last] + x[last] * (at - t[last])

    now = t[rows]
    past = x[rows] - (integral(now) - integral(now - span)) / span
    clean = (integral(now + span) - integral(now)) / span - x[rows]
    past[now < span] = np.nan
    clean[now + span > t[-1]] = np.nan
    return {"paper": clean + past, "clean": clean, "past": past}


def build_clock_day(cfg: Config, product: str, day: dt.date) -> str:
    """Replay one session again and store these targets for the rows that the main dataset holds."""
    book, _ = session_book(cfg, product, day)
    rows = sampled_rows(len(book.ts_recv), cfg.data["runs_per_day"], cfg.data["run_length"])
    at = rows.ravel()
    mid = (book.price[:, 0, 0].astype(np.float64) + book.price[:, 1, 0]) / 2
    out = {"run_length": rows.shape[1], "features": features(book)[at].astype(np.float32), "ts": book.ts_recv[at]}
    for seconds in CLOCK_SECONDS:
        for name, move in clock_moves(mid, book.ts_recv, at, seconds).items():
            out[f"{name}_{seconds:g}s"] = move.astype(np.float32)
    return f"{product} {day}: {save(path(on_clock(cfg), product, day), out):.0f} MB"
