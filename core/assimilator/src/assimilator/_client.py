"""The only place that talks to Databento: fee guard, rate limit, retries, count check."""

from __future__ import annotations

import datetime as dt
import logging
import threading
import time
import warnings
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import databento as db

from ._config import DATASET, KEY_VAR, variables

log = logging.getLogger("assimilator")

# Old days have known quality flags; a warning per file would bury everything else. Set once,
# because changing filters around each request is not thread-safe.
warnings.filterwarnings("ignore", message="The streaming request contained one or more days")

Symbols = str | list[str] | list[int]


class NotFreeError(RuntimeError):
    """Databento quotes a price, so the request is outside the subscription."""


class IncompleteError(RuntimeError):
    """The received data does not hold the number of records Databento reports."""


class RateLimiter:
    """Spaces calls at least 1/rate seconds apart, across threads."""

    def __init__(self, rate: float):
        self._gap, self._next, self._lock = 1.0 / rate, 0.0, threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            at = max(now, self._next)
            self._next = at + self._gap
        time.sleep(max(0.0, at - now))


def _transient(exc: Exception) -> bool:
    if isinstance(exc, db.BentoHttpError):
        return exc.http_status in (408, 429) or exc.http_status >= 500
    # Dropped connections and truncated bodies; anything else is a bug or a refusal.
    return isinstance(exc, (OSError, db.BentoError, IncompleteError))


class Client:
    """Wraps `databento.Historical` (or a fake with the same methods, in tests)."""

    def __init__(self, historical: Any, *, attempts: int = 5, backoff: float = 2.0, rate: float = 15):
        self._api = historical
        self._attempts, self._backoff = attempts, backoff
        self._limit = RateLimiter(rate)  # Databento allows 20 metadata requests a second

    def _retry(self, call: Callable[[], Any]) -> Any:
        for attempt in range(1, self._attempts + 1):
            try:
                return call()
            except Exception as exc:
                if attempt == self._attempts or not _transient(exc):
                    raise
                pause = self._backoff * 2 ** (attempt - 1)
                log.warning("%s; retry in %.0f s", type(exc).__name__, pause)
                time.sleep(pause)

    def _meta(self, name: str, **kwargs: Any) -> Any:
        def call() -> Any:
            self._limit.wait()
            return getattr(self._api.metadata, name)(dataset=DATASET, **kwargs)

        return self._retry(call)

    def available(self) -> dict[str, tuple[dt.date, dt.date]]:
        """Per schema, the [first, end) range of complete UTC days."""
        ranges = self._meta("get_dataset_range")["schema"]
        out = {
            schema: (dt.date.fromisoformat(r["start"][:10]), dt.date.fromisoformat(r["end"][:10]))
            for schema, r in ranges.items()
        }
        # A recent day may still be in processing: stop before the first such day.
        last = max(end for _, end in out.values())
        recent = self._meta(
            "get_dataset_condition", start_date=last - dt.timedelta(days=7), end_date=last
        )
        pending = [
            dt.date.fromisoformat(str(d["date"])) for d in recent if d["condition"] == "pending"
        ]
        if pending:
            out = {s: (a, min(b, min(pending))) for s, (a, b) in out.items()}
        return out

    def size(self, schema: str, symbols: Symbols, stype: str, start: dt.date, end: dt.date) -> int:
        """Uncompressed bytes."""
        return int(self._meta("get_billable_size", **_query(schema, symbols, stype, start, end)))

    def quote(self, schema: str, symbols: Symbols, stype: str, start: dt.date, end: dt.date) -> float:
        return float(self._meta("get_cost", **_query(schema, symbols, stype, start, end)))

    def count(self, schema: str, symbols: Symbols, stype: str, start: dt.date, end: dt.date) -> int:
        return int(self._meta("get_record_count", **_query(schema, symbols, stype, start, end)))

    def fetch(
        self,
        schema: str,
        symbols: Symbols,
        stype: str,
        start: dt.date,
        end: dt.date,
        path: Path,
        expected: int,
    ) -> db.DBNStore:
        """Stream one request to `path`. Refused unless Databento quotes exactly $0."""
        cost = self.quote(schema, symbols, stype, start, end)
        if cost != 0:
            raise NotFreeError(
                f"{schema} {symbols if isinstance(symbols, str) else len(symbols)} "
                f"{start}..{end} is quoted at ${cost:g}: not covered by the subscription"
            )

        def call() -> db.DBNStore:
            path.unlink(missing_ok=True)
            self._api.timeseries.get_range(
                dataset=DATASET, path=path, **_query(schema, symbols, stype, start, end)
            )
            store = db.DBNStore.from_file(path)
            got = sum(len(chunk) for chunk in store.to_ndarray(count=1_000_000))
            if got != expected:
                raise IncompleteError(f"{path.name}: {got} records, expected {expected}")
            return store

        return self._retry(call)

    def raw_symbols(
        self, ids: Iterable[int], start: dt.date, end: dt.date
    ) -> list[tuple[int, dt.date, dt.date, str]]:
        """(instrument_id, from, to, raw symbol) intervals; ids are reused over time."""
        ids = [int(i) for i in ids]
        chunks = [ids[i : i + 2000] for i in range(0, len(ids), 2000)]  # the API's maximum

        def resolve(chunk: list[int]) -> dict:
            return self._retry(
                lambda: self._api.symbology.resolve(
                    dataset=DATASET,
                    symbols=chunk,
                    stype_in="instrument_id",
                    stype_out="raw_symbol",
                    start_date=start,
                    end_date=end,
                )
            )["result"]

        day = dt.date.fromisoformat
        with ThreadPoolExecutor(8) as pool:
            return [
                (int(iid), day(s["d0"]), day(s["d1"]), s["s"])
                for result in pool.map(resolve, chunks)
                for iid, spans in result.items()
                for s in spans
            ]


def _query(schema: str, symbols: Symbols, stype: str, start: dt.date, end: dt.date) -> dict:
    return {
        "schema": schema,
        "symbols": symbols,
        "stype_in": stype,
        "start": start.isoformat(),
        "end": end.isoformat(),
    }


def connect() -> Client:
    """A client using DATABENTO_API_KEY from the environment or the env file."""
    key = variables().get(KEY_VAR)
    if not key:
        raise RuntimeError(
            f"{KEY_VAR} is not set. Export it or put it in ~/.config/locutus/databento.env"
        )
    return Client(db.Historical(key))
