"""Plan and run downloads: `backfill` for history, `update` for the days since."""

from __future__ import annotations

import contextlib
import datetime as dt
import logging
import os
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import databento as db
import polars as pl

from ._client import Client, NotFreeError, connect
from ._config import BAR_SCHEMAS, GB, Settings, load_settings
from ._convert import DAY_NS, bars_frame, day_ns, definitions_frame, write_parquet
from ._store import ONE_DAY, PERIOD, Part, Store, partitions

log = logging.getLogger("assimilator")

# Uncompressed DBN bytes per byte in the store, measured in December 2026 (docs/decisions/0002).
RATIO = {
    "ohlcv-1d": 3.8,
    "ohlcv-1h": 4.7,
    "ohlcv-1m": 6.0,
    "ohlcv-1s": 6.0,
    "definition": 400.0,
    "mbo": 3.0,
}
RECORD_BYTES = {"mbo": 56, "definition": 520}  # bars: 56
BIG_FILE = 200_000_000  # uncompressed bytes; bigger files are converted one at a time
KINDS = ("definitions", "mbo", "bars")
MBO_WINDOW = 32 * ONE_DAY  # a little over the month covered; days that cost money are skipped


@dataclass
class Report:
    files: int = 0
    bytes: int = 0
    lost: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    stopped: str = ""  # why the run ended early

    @property
    def ok(self) -> bool:
        return not self.failed and not self.stopped

    def __str__(self) -> str:
        text = f"{self.files} files, {self.bytes / GB:.2f} GB written"
        if self.lost:
            text += f"; lost (no longer in the subscription): {', '.join(self.lost)}"
        if self.failed:
            text += f"; failed: {', '.join(self.failed)}"
        if self.stopped:
            text += f"; stopped: {self.stopped}"
        return text


@dataclass(frozen=True)
class _Task:
    schema: str
    product: str
    key: str
    start: dt.date  # of the finished partition
    end: dt.date
    fetch_from: dt.date  # later than start when the partition is being extended

    @property
    def name(self) -> str:
        return "/".join(x for x in (self.schema, self.product, self.key) if x)

    @property
    def query(self) -> tuple[str, str]:
        if self.schema == "mbo":
            return f"{self.product}.v.0", "continuous"  # the highest-volume contract
        if self.schema == "definition":
            return f"{self.product}.FUT", "parent"
        return "ALL_SYMBOLS", "raw_symbol"


def _tasks(
    store: Store, schema: str, product: str, start: dt.date, end: dt.date
) -> list[_Task]:
    """Partitions of [start, end) that are missing or incomplete, oldest first."""
    have = {p.key: p for p in store.parts(schema, product)}
    out = []
    for key, first, stop in partitions(schema, start, end):
        a, b = max(first, start), min(stop, end)
        old = have.get(key)
        if old is None:
            out.append(_Task(schema, product, key, a, b, a))
        elif old.start <= a and old.end >= b:
            continue
        elif old.start <= a:
            out.append(_Task(schema, product, key, old.start, b, old.end))
        else:
            b = max(b, old.end)
            out.append(_Task(schema, product, key, a, b, a))
    return out


class _Runner:
    """Downloads in parallel; converts big files one at a time to bound memory."""

    def __init__(self, client: Client, store: Store, settings: Settings):
        self.client, self.store, self.settings = client, store, settings
        self.report = Report()
        self._convert = threading.Lock()
        self._budget = threading.Lock()
        self._reserved = 0
        self._used = store.used_bytes()

    def run(
        self, tasks: Iterable[_Task], *, limited: bool = True, lost_from: dict | None = None
    ) -> None:
        """`limited`: stop at the size limit (free disk space is always respected).

        `lost_from`: per product, the first stored MBO day; later days that now cost money are lost.
        """
        tasks, stop, done = list(tasks), threading.Event(), 0

        def one(task: _Task) -> None:
            nonlocal done
            if stop.is_set():
                return
            try:
                reason = self._one(task, limited)
            except NotFreeError as exc:
                if task.schema == "mbo":
                    if task.product in (lost_from or {}):
                        self._lost(task)
                    return
                # Bars and definitions are free for all dates: something changed, so stop.
                stop.set()
                self.report.stopped = str(exc)
                return
            except Exception as exc:
                log.error("%s: %s: %s", task.name, type(exc).__name__, exc)
                self.report.failed.append(task.name)
                return
            if reason:
                stop.set()
                self.report.stopped = reason
                return
            done += 1
            if done % 25 == 0 or done == len(tasks):
                log.info("%s: %d/%d files, %.1f GB in the store",
                         task.schema, done, len(tasks), self._used / GB)  # fmt: skip

        pool = ThreadPoolExecutor(max(1, self.settings.workers))
        try:
            list(pool.map(one, tasks))
        except BaseException:  # Ctrl-C: let running files finish, start no more
            stop.set()
            raise
        finally:
            pool.shutdown(wait=True, cancel_futures=True)

    def _lost(self, task: _Task) -> None:
        self.report.lost.append(f"{task.product} {task.key}")
        self.store.record(
            Part(task.schema, task.product, task.key, task.start, task.end, state="lost")
        )

    def _reserve(self, need: int, limited: bool) -> str:
        with self._budget:
            planned = self._used + self._reserved + need
            if limited and planned > self.settings.limit_bytes:
                return f"size limit of {self.settings.limit_bytes / GB:.0f} GB reached"
            free = self.store.free_bytes() - self._reserved - need
            if free < self.settings.keep_free_bytes:
                return f"less than {self.settings.keep_free_bytes / GB:.0f} GB would be left free"
            self._reserved += need
            return ""

    def _one(self, task: _Task, limited: bool) -> str:
        symbols, stype = task.query
        window = (task.fetch_from, task.end)
        try:
            count = self.client.count(task.schema, symbols, stype, *window)
        except db.BentoClientError as exc:
            # The product was not listed yet, so its symbol resolves to nothing.
            if exc.http_status != 422 or "symbology" not in str(exc):
                raise
            count = 0
        raw = count * RECORD_BYTES.get(task.schema, 56)
        need = int(raw / RATIO[task.schema])
        if reason := self._reserve(need, limited):
            return reason
        try:
            self._download(task, count, raw)
        finally:
            with self._budget:
                self._reserved -= need
        return ""

    def _download(self, task: _Task, count: int, raw: int) -> None:
        symbols, stype = task.query
        path = self.store.path(task.schema, task.product, task.key)
        old = next(
            (p for p in self.store.parts(task.schema, task.product) if p.key == task.key), None
        )
        extending = old is not None and task.fetch_from > task.start
        size, instrument = old.bytes if extending else 0, ""
        if count:
            tmp = self.store.staging / f"{task.schema}-{task.product}-{task.key}.dbn.zst"
            data = self.client.fetch(
                task.schema, symbols, stype, task.fetch_from, task.end, tmp, count
            )
            if task.schema == "mbo":
                ids = {s["symbol"] for spans in data.mappings.values() for s in spans}
                instrument = ",".join(sorted(ids))
                size = tmp.stat().st_size
                path.parent.mkdir(parents=True, exist_ok=True)
                os.replace(tmp, path)
            else:
                with self._convert if raw > BIG_FILE else contextlib.nullcontext():
                    if task.schema == "definition":
                        frame, order = definitions_frame(data), ["raw_symbol", "ts_recv"]
                    else:
                        frame = bars_frame(data, self._symbols(task), self.client.raw_symbols)
                        order = ["symbol", "ts_event"]
                        if len(frame) != count:
                            raise ValueError(f"{len(frame)} bars from {count} records")
                    if extending and path.exists():
                        frame = pl.concat([pl.read_parquet(path), frame]).sort(order)
                    size = write_parquet(frame, path)
                tmp.unlink()
        self.store.record(
            Part(
                task.schema, task.product, task.key, task.start, task.end,
                rows=count + (old.rows if extending else 0),
                bytes=size,
                raw_bytes=raw + (old.raw_bytes if extending else 0),
                symbol=instrument,
            )
        )  # fmt: skip
        with self._budget:
            added = size - (old.bytes if old else 0)
            self._used += added
            self.report.bytes += added
            self.report.files += bool(count)

    def _symbols(self, task: _Task) -> pl.DataFrame | None:
        """Symbols of finer bars come from the daily bars: a traded id always has one."""
        if task.schema == "ohlcv-1d":
            return None
        files = [
            self.store.path("ohlcv-1d", "", p.key)
            for p in self.store.parts("ohlcv-1d")
            if p.rows and p.start < task.end and p.end > task.fetch_from
        ]
        if not files:
            return None
        day = pl.col("ts_event") // DAY_NS
        return (
            pl.scan_parquet(files)
            .filter(pl.col("ts_event").is_between(
                day_ns(task.fetch_from), day_ns(task.end), closed="left"))
            .select("instrument_id", day.alias("day"), "symbol")
            .unique(["instrument_id", "day"])
            .collect()
        )  # fmt: skip


def _bar_end(available: dict, schema: str) -> dt.date:
    return min(available[schema][1], available["ohlcv-1d"][1])


def backfill(
    kinds: Iterable[str] = KINDS,
    *,
    schemas: Iterable[str] = BAR_SCHEMAS,
    since: dt.date | None = None,
    settings: Settings | None = None,
    client: Client | None = None,
) -> Report:
    """Download everything the subscription covers that is not in the store yet.

    `kinds`: any of "definitions", "mbo", "bars". `schemas` narrows the bars, `since` (first
    day) everything, and `settings.products` the MBO and definitions. Safe to interrupt and repeat: finished files are kept and skipped. Bars go
    newest first, so a size limit costs the oldest history.
    """
    if unknown := set(kinds) - set(KINDS):
        raise ValueError(f"unknown kinds {sorted(unknown)}; choose from {KINDS}")
    if unknown := set(schemas) - set(BAR_SCHEMAS):
        raise ValueError(f"unknown schemas {sorted(unknown)}; choose from {BAR_SCHEMAS}")
    settings, client = settings or load_settings(), client or connect()
    store = Store(settings.root)
    with store.lock():
        available, runner = client.available(), _Runner(client, store, settings)

        def begin(schema: str) -> dt.date:
            first = available[schema][0]
            return max(first, since) if since else first

        if "definitions" in kinds:
            end = available["definition"][1]
            tasks = [t for p in settings.products
                     for t in _tasks(store, "definition", p, begin("definition"), end)]  # fmt: skip
            runner.run(sorted(tasks, key=lambda t: t.key, reverse=True))
        if "mbo" in kinds and not runner.report.stopped:
            _run_mbo(runner, available, since)
        if "bars" in kinds:
            for schema in (s for s in BAR_SCHEMAS if s in set(schemas)):
                if runner.report.stopped:
                    break
                tasks = _tasks(store, schema, "", begin(schema), _bar_end(available, schema))
                runner.run(reversed(tasks))
        return runner.report


def _run_mbo(runner: _Runner, available: dict, since: dt.date | None = None) -> None:
    """Every missing day still covered, oldest first because those expire first."""
    end = available["mbo"][1]
    window = max(end - MBO_WINDOW, since or dt.date.min)
    tasks, first = [], {}
    for product in runner.settings.products:
        if have := [p.start for p in runner.store.parts("mbo", product) if p.rows]:
            first[product] = min(have)
        tasks += _tasks(runner.store, "mbo", product, first.get(product, window), end)
    runner.run(sorted(tasks, key=lambda t: t.key), lost_from=first)


def update(*, settings: Settings | None = None, client: Client | None = None) -> Report:
    """Append the complete UTC days since the last run to whatever was backfilled.

    Bars go on past the size limit (while disk space lasts); MBO pauses there.
    """
    settings = settings or load_settings()
    store = Store(settings.root)
    with store.lock():
        if not store.parts():
            log.warning("nothing to update in %s: run a backfill first", settings.root)
            return Report()
        client = client or connect()
        available, runner = client.available(), _Runner(client, store, settings)
        for schema in BAR_SCHEMAS:
            if have := store.parts(schema):
                last = max(p.end for p in have)
                runner.run(_tasks(store, schema, "", last, _bar_end(available, schema)),
                           limited=False)  # fmt: skip
        tasks = []
        for product in settings.products:
            if have := store.parts("definition", product):
                last = max(p.end for p in have)
                tasks += _tasks(store, "definition", product, last, available["definition"][1])
        runner.run(tasks, limited=False)
        if store.parts("mbo") and not runner.report.stopped:
            _run_mbo(runner, available)
        return runner.report


def estimate(*, settings: Settings | None = None, client: Client | None = None) -> pl.DataFrame:
    """Uncompressed size and expected disk use of the full scope, and what is stored already."""
    settings, client = settings or load_settings(), client or connect()
    available, store = client.available(), Store(settings.root)
    jobs: list[tuple[str, str, Callable[[], int]]] = []
    for schema in BAR_SCHEMAS:
        a, b = available[schema]
        jobs.append((schema, "all symbols",
                     lambda s=schema, a=a, b=b: client.size(s, "ALL_SYMBOLS", "raw_symbol", a, b)))  # fmt: skip
    a, b = available["definition"]
    parents = [f"{p}.FUT" for p in settings.products]
    jobs.append(("definition", f"{len(parents)} products",
                 lambda a=a, b=b: client.size("definition", parents, "parent", a, b)))  # fmt: skip
    a, b = available["mbo"][1] - 30 * ONE_DAY, available["mbo"][1]
    for p in settings.products:
        jobs.append(("mbo", p, lambda p=p: client.size("mbo", f"{p}.v.0", "continuous", a, b)))
    with ThreadPoolExecutor(settings.workers) as pool:
        sizes = list(pool.map(lambda job: job[2](), jobs))
    stored = {s: sum(p.bytes for p in store.parts(s)) for s in PERIOD}
    mbo = {p: sum(x.bytes for x in store.parts("mbo", p)) for p in settings.products}
    return pl.DataFrame(
        [
            {
                "schema": schema,
                "scope": scope,
                "uncompressed_gb": size / GB,
                "expected_disk_gb": size / RATIO[schema] / GB,
                "stored_gb": (mbo[scope] if schema == "mbo" else stored[schema]) / GB,
            }
            for (schema, scope, _), size in zip(jobs, sizes)
        ]
    )


