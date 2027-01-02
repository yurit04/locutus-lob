"""Files of the store. History is one Parquet file per complete UTC day, so a file's presence
says the day is there; live recordings are one file per connection.

    index/<asset>/<day>.parquet
    quotes/<asset>-<horizon>/<day>.parquet
    kalshi/<series>/<day>.parquet
    live/<feed>/<day>/<HHMMSS.ffffff>.zst
"""

from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import os
from collections.abc import Iterator
from pathlib import Path

import polars as pl

from ._config import NS

ONE_DAY = dt.timedelta(days=1)


class BusyError(RuntimeError):
    """Another process is doing the same job."""


def day_ns(day: dt.date) -> int:
    return (day - dt.date(1970, 1, 1)).days * 86_400 * NS


def to_ns(when: dt.date | int) -> int:
    """A UTC day's start, or integer nanoseconds as they are."""
    return when if isinstance(when, int) else day_ns(when)


def days(start: int, end: int) -> Iterator[dt.date]:
    day = dt.date(1970, 1, 1) + dt.timedelta(days=start // (86_400 * NS))
    while day_ns(day) < end:
        yield day
        day += ONE_DAY


def write_parquet(frame: pl.DataFrame, path: Path) -> None:
    """Atomic: a reader or a crash never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    frame.write_parquet(part, compression="zstd")
    os.replace(part, path)


def read_days(folder: Path, start: int, end: int) -> pl.DataFrame | None:
    """Every stored day touching [start, end), or None when there is none."""
    paths = [p for d in days(start, end) if (p := folder / f"{d}.parquet").exists()]
    return pl.read_parquet(paths) if paths else None


def used_bytes(root: Path) -> int:
    return sum(p.stat().st_size for p in root.rglob("*") if p.is_file())


@contextlib.contextmanager
def lock(root: Path, job: str) -> Iterator[None]:
    """One process per job; released by the OS even if the process is killed."""
    root.mkdir(parents=True, exist_ok=True)
    with open(root / f".{job}.lock", "w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BusyError(f"another `interplex {job}` is running on {root}") from None
        yield
