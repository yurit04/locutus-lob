"""Samples of book states with targets, one file per product and day.

Everything about a state t uses rows up to t, except the targets. The clock is `ts_recv`.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import NamedTuple

import numpy as np
import polars as pl
from assimilator import load_definitions, load_mbo_array, scan_bars
from regenerator import MISSING, Levels, book_levels

from ._config import Config
from ._labels import classes, flat_threshold, later_moves, smoothed_moves

FEATURES = ("queue_imbalance", "depth_imbalance", "spread", "order_flow", "activity")
FLOW_WINDOW = 100  # states
ACTIVITY_WINDOW = 1000


def path(cfg: Config, product: str, day: dt.date) -> Path:
    return cfg.root / "states" / product / f"{day}.npz"


def usable(book: Levels) -> Levels:
    """Without states that are crossed or lack one of the levels."""
    ok = (book.price != MISSING).all(axis=(1, 2)) & (book.price[:, 0, 0] < book.price[:, 1, 0])
    return book if ok.all() else Levels(*(x[ok] for x in book))


def features(book: Levels) -> np.ndarray:
    """The linear baseline's inputs besides the past move, n x len(FEATURES)."""
    price, size = book.price, book.size
    bid, ask = (size[:, s, 0].astype(np.float64) for s in (0, 1))
    all_bids, all_asks = (size[:, s].sum(axis=1) for s in (0, 1))
    # Order-flow imbalance at the touch (Cont, Kukanov, Stoikov, 2014)
    flow = np.zeros(len(size))
    for s, sign in ((0, 1), (1, -1)):  # a higher bid and a lower offer are both improvements
        px, q = price[:, s, 0] * sign, (bid, ask)[s]
        flow[1:] += sign * ((px[1:] >= px[:-1]) * q[1:] - (px[1:] <= px[:-1]) * q[:-1])

    def trailing(x, window=FLOW_WINDOW):  # average of the last states, fewer at the start
        total = np.concatenate([[0.0], np.cumsum(x)])
        end = np.arange(1, len(total))
        begin = np.maximum(end - window, 0)
        return (total[end] - total[begin]) / (end - begin)

    mid2 = price[:, 0, 0].astype(np.int64) + price[:, 1, 0]
    moved = np.concatenate([[False], mid2[1:] != mid2[:-1]])

    return np.column_stack(
        [
            (bid - ask) / (bid + ask),
            (all_bids - all_asks) / (all_bids + all_asks),
            price[:, 1, 0] - price[:, 0, 0],
            trailing(flow) / trailing((bid + ask) / 2),
            # Mid changes per 1,000 states, in logs. It tells products that hardly move from busy ones.
            np.log1p(1000 * trailing(moved, ACTIVITY_WINDOW)),
        ]
    )


def flatten(book: Levels) -> np.ndarray:
    """n x 4*depth in the paper's order: offer price, offer size, bid price, bid size per level."""
    parts = (book.price[:, 1], book.size[:, 1], book.price[:, 0], book.size[:, 0])
    return np.stack(parts, axis=2).reshape(len(book.price), -1)


def averages(book: Levels) -> tuple[np.ndarray, np.ndarray]:
    """Mean and variance of each input of `flatten`, one column at a time to save memory."""
    columns = (
        x[:, s, j].astype(np.float64)
        for j in range(book.price.shape[2]) for s in (1, 0) for x in (book.price, book.size)
    )  # fmt: skip
    mean, var = zip(*((c.mean(), c.var()) for c in columns))
    return np.array(mean), np.array(var)


def sampled_rows(n: int, runs: int, length: int) -> np.ndarray:
    """runs x length row numbers: evenly spaced unbroken runs, fewer if they would overlap."""
    runs = min(runs, n // length)
    if runs == 0:
        raise ValueError(f"only {n} states, fewer than one run of {length}")
    starts = np.linspace(0, n - length, runs).astype(np.int64)
    return starts[:, None] + np.arange(length)


def session_book(cfg: Config, product: str, day: dt.date) -> tuple[Levels, dict]:
    """The usable book states of one session, and its contract, tick and numbers of states."""
    messages = load_mbo_array(product, day)
    contract = int(messages["instrument_id"][0])
    if (messages["instrument_id"] != contract).any():
        raise ValueError(f"{product} {day}: more than one contract")
    terms = load_definitions(product, day).filter(pl.col("instrument_id") == contract)
    tick = int(terms["min_price_increment"][0])
    start, end = (
        int(dt.datetime.combine(day, dt.time.fromisoformat(t), dt.UTC).timestamp()) * 10**9
        for t in cfg.data["session_utc"]
    )
    raw = book_levels(messages, tick, cfg.data["depth"], start, end)
    del messages
    book = usable(raw)
    n = len(book.ts_recv)
    return book, {"contract": contract, "tick": tick, "states": n, "dropped": len(raw.ts_recv) - n}


def save(file: Path, arrays: dict) -> float:
    """Write an npz file and return its size in MB. A file under its final name is complete."""
    file.parent.mkdir(parents=True, exist_ok=True)
    part = file.with_suffix(".part")
    with part.open("wb") as f:
        np.savez(f, **arrays)
    part.rename(file)
    return file.stat().st_size / 1e6


def build_day(cfg: Config, product: str, day: dt.date) -> str:
    """Replay one session and store its sample. Days used only to normalize keep the averages alone."""
    book, out = session_book(cfg, product, day)
    n, (mean, var) = out["states"], averages(book)
    out |= {"mean": mean, "var": var}
    if day not in cfg.days["normalize"]:
        rows = sampled_rows(n, cfg.data["runs_per_day"], cfg.data["run_length"])
        at = rows.ravel()
        mid = (book.price[:, 0, 0].astype(np.float64) + book.price[:, 1, 0]) / 2
        sample = Levels(*(x[at] for x in book))
        out |= {"states_x": flatten(sample), "run_length": rows.shape[1]}
        out["features"] = features(book)[at].astype(np.float32)
        for k in cfg.task["horizons"]:
            for name, move in smoothed_moves(mid, k).items():
                out[f"{name}_{k}"] = move[at].astype(np.float32)
            for ms in cfg.task["delays_ms"]:
                move = later_moves(mid, book.ts_recv, at, k, ms * 10**6)
                out[f"later{ms}_{k}"] = move.astype(np.float32)
    size = save(path(cfg, product, day), out)
    return f"{product} {day}: {n:,} states, {out['dropped']:,} dropped, {size:.0f} MB"


def roll_gap(product: str, day: dt.date, old: int, new: int) -> float:
    """Price of contract `new` minus that of `old` at the end of `day`, from the daily bars."""
    bars = scan_bars("ohlcv-1d", product=product, start=day, end=day + dt.timedelta(days=1))
    close = dict(bars.select("instrument_id", "close").collect().iter_rows())
    return close[new] - close[old]


def pooled(stats: list[dict], gaps: list[float]) -> tuple[np.ndarray, np.ndarray]:
    """Mean and deviation of the inputs over earlier sessions, weighted by states.

    `gaps[i]` ticks are added to the prices of session i, to express them in today's contract.
    """
    weight = np.array([s["states"] for s in stats], float)
    weight /= weight.sum()
    is_price = np.arange(len(stats[0]["mean"])) % 2 == 0
    means = np.array([s["mean"] + g * is_price for s, g in zip(stats, gaps)])
    mean = weight @ means
    var = weight @ (np.array([s["var"] for s in stats]) + (means - mean) ** 2)
    return mean, np.sqrt(var)


def normalizer(cfg: Config, product: str, day: dt.date) -> tuple[np.ndarray, np.ndarray]:
    """Mean and deviation per input for `day`, from the sessions before it only."""
    sessions = cfg.sessions
    i, count = sessions.index(day), cfg.data["normalize_sessions"]
    if i < count:
        raise ValueError(f"{day} has fewer than {count} earlier sessions")
    before = sessions[i - count : i]
    stats = []
    for d in [*before, day]:
        with np.load(path(cfg, product, d)) as f:
            stats.append({k: f[k] for k in ("contract", "tick", "states", "mean", "var")})
    gaps = [0.0] * count
    for j in range(count - 1, -1, -1):  # from today backwards, adding each roll on the way
        gap = gaps[j + 1] if j + 1 < count else 0.0
        old, new = int(stats[j]["contract"]), int(stats[j + 1]["contract"])
        if old != new:
            gap += roll_gap(product, before[j], old, new) * 1e9 / int(stats[j]["tick"])
        gaps[j] = gap
    return pooled(stats[:count], gaps)


class Split(NamedTuple):
    """Samples of several product-days end to end. A window ends at a row in `ends`."""

    x: np.ndarray  # rows x inputs, float32, normalized
    y: np.ndarray  # class, -1 if unknown
    past: np.ndarray  # past move in ticks, for the baselines
    features: np.ndarray
    later: np.ndarray  # rows x delays, ticks
    group: np.ndarray  # number of the product-day
    ends: np.ndarray  # rows with a full window behind them and a known class
    groups: list[tuple[str, dt.date]]


def threshold(cfg: Config, product: str, label: str, k: int, days: list[dt.date]) -> float:
    """The flat threshold from the training days. Never call it with later days."""
    moves = []
    for day in days:
        with np.load(path(cfg, product, day)) as f:
            moves.append(f[f"{label}_{k}"])
    return flat_threshold(np.concatenate(moves))


def load_split(
    cfg: Config, products: list[str], days: list[dt.date], label: str, k: int | str,
    train_days: list[dt.date], relative: bool = False, inputs: bool = True,
) -> Split:  # fmt: skip
    """`relative` gives prices as ticks from the mid instead of z-scores.

    Without `inputs`, `x` and `later` are left empty: the regressions do not need them, and loading is fast.
    """
    parts, groups = [], []
    for product in products:
        flat = threshold(cfg, product, label, k, train_days)
        for day in days:
            with np.load(path(cfg, product, day)) as f:
                length, y = int(f["run_length"]), classes(f[f"{label}_{k}"], flat)
                past, feats = f[f"past_{k}"], f["features"]
                x = later = np.zeros((len(y), 0), np.float32)
                if inputs:
                    raw, (mean, dev) = f["states_x"], normalizer(cfg, product, day)
                    x = ((raw - mean) / dev).astype(np.float32)
                    if relative:
                        mid = (raw[:, 0] + raw[:, 2]) / 2
                        x[:, ::2] = (raw[:, ::2] - mid[:, None]) / 10
                    later = np.column_stack([f[f"later{ms}_{k}"] for ms in cfg.task["delays_ms"]])
            window = np.arange(len(y)) % length >= cfg.train["lookback"] - 1
            known = (y >= 0) & np.isfinite(past)
            parts.append((x, y, past, feats, later, np.full(len(y), len(groups)), window & known))
            groups.append((product, day))
    *arrays, ends = (np.concatenate(p) for p in zip(*parts))
    return Split(*arrays, np.flatnonzero(ends), groups)


def spread_out(split: Split, per_group: int) -> np.ndarray:
    """Up to `per_group` evenly spaced window ends of every product-day, for scoring."""
    out = []
    for g in range(len(split.groups)):
        ends = split.ends[split.group[split.ends] == g]
        out.append(ends[np.linspace(0, len(ends) - 1, min(per_group, len(ends))).astype(np.int64)])
    return np.concatenate(out)


def drawn(split: Split, per_group: int, rng: np.random.Generator) -> np.ndarray:
    """`per_group` random window ends of every product-day, shuffled, for one epoch."""
    out = []
    for g in range(len(split.groups)):
        ends = split.ends[split.group[split.ends] == g]
        out.append(rng.choice(ends, min(per_group, len(ends)), replace=False))
    return rng.permutation(np.concatenate(out))
