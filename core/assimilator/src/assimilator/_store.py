"""Files, manifest and lock of the local store.

    bars/<schema>/<partition>.parquet      partition: day for 1s, month for the rest
    definitions/<product>/<year>.parquet
    mbo/<product>/<day>.dbn.zst
    manifest.sqlite, .lock, .staging/
"""

from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import shutil
import sqlite3
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

PERIOD = {
    "ohlcv-1d": "month",
    "ohlcv-1h": "month",
    "ohlcv-1m": "month",
    "ohlcv-1s": "day",
    "definition": "year",
    "mbo": "day",
}
ONE_DAY = dt.timedelta(days=1)


class BusyError(RuntimeError):
    """Another process is writing to the store."""


@dataclass(frozen=True)
class Part:
    """One file of the store, covering the UTC days [start, end)."""

    schema: str
    product: str  # "" for bars, which hold every symbol
    key: str
    start: dt.date
    end: dt.date
    rows: int = 0
    bytes: int = 0
    raw_bytes: int = 0  # uncompressed DBN size
    state: str = "ok"  # or "lost": left the subscription's window before it was downloaded
    symbol: str = ""  # MBO: instrument id behind the continuous symbol that day


def partitions(schema: str, start: dt.date, end: dt.date) -> list[tuple[str, dt.date, dt.date]]:
    """(key, first day, end day) of every partition touching [start, end), not clipped."""
    period, out = PERIOD[schema], []
    while start < end:
        if period == "year":
            first, stop, key = dt.date(start.year, 1, 1), dt.date(start.year + 1, 1, 1), f"{start:%Y}"
        elif period == "month":
            first = start.replace(day=1)
            stop, key = (first + 31 * ONE_DAY).replace(day=1), f"{start:%Y-%m}"
        else:
            first, stop, key = start, start + ONE_DAY, start.isoformat()
        out.append((key, first, stop))
        start = stop
    return out


class Store:
    def __init__(self, root: Path):
        self.root = root

    def path(self, schema: str, product: str, key: str) -> Path:
        if schema == "mbo":
            return self.root / "mbo" / product / f"{key}.dbn.zst"
        if schema == "definition":
            return self.root / "definitions" / product / f"{key}.parquet"
        return self.root / "bars" / schema / f"{key}.parquet"

    @property
    def staging(self) -> Path:
        path = self.root / ".staging"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @contextlib.contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(self.root / "manifest.sqlite", timeout=60)
        try:
            with con:
                con.execute(
                    "create table if not exists parts (schema text, product text, key text,"
                    " start text, end text, rows int, bytes int, raw_bytes int, state text,"
                    " symbol text, updated_ns int, primary key (schema, product, key))"
                )
                yield con
        finally:
            con.close()

    def record(self, part: Part) -> None:
        with self._db() as con:
            con.execute(
                "insert or replace into parts values (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    part.schema, part.product, part.key,
                    part.start.isoformat(), part.end.isoformat(),
                    part.rows, part.bytes, part.raw_bytes, part.state, part.symbol,
                    time.time_ns(),
                ),
            )  # fmt: skip

    def parts(self, schema: str | None = None, product: str | None = None) -> list[Part]:
        if not (self.root / "manifest.sqlite").exists():
            return []
        with self._db() as con:
            rows = con.execute(
                "select schema, product, key, start, end, rows, bytes, raw_bytes, state, symbol"
                " from parts where (:schema is null or schema = :schema)"
                " and (:product is null or product = :product)"
                " order by schema, product, start",
                {"schema": schema, "product": product},
            ).fetchall()
        day = dt.date.fromisoformat
        return [Part(r[0], r[1], r[2], day(r[3]), day(r[4]), *r[5:]) for r in rows]

    def used_bytes(self) -> int:
        return sum(p.bytes for p in self.parts())

    def free_bytes(self) -> int:
        self.root.mkdir(parents=True, exist_ok=True)
        return shutil.disk_usage(self.root).free

    @contextlib.contextmanager
    def lock(self) -> Iterator[None]:
        """One writer at a time; released by the OS even if the process is killed."""
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self.root / ".lock", "w") as fh:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise BusyError(f"another assimilate process is writing to {self.root}") from None
            # Only leftovers of an interrupted run can be here now that we hold the lock.
            shutil.rmtree(self.root / ".staging", ignore_errors=True)
            yield
