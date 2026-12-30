"""Readers. They touch only local files and never the network."""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable

import databento as db
import numpy as np
import polars as pl

from ._config import BAR_SCHEMAS, GB, Settings, load_settings
from ._convert import PRICES, day_ns
from ._store import ONE_DAY, Part, Store

When = dt.date | str | int


def _day(value: dt.date | str) -> dt.date:
    return dt.date.fromisoformat(value) if isinstance(value, str) else value


def _ns(value: When) -> int:
    return value if isinstance(value, int) else day_ns(_day(value))


def _store(settings: Settings | None) -> Store:
    return Store((settings or load_settings()).root)


def scan_bars(
    schema: str,
    symbols: str | Iterable[str] | None = None,
    start: When | None = None,
    end: When | None = None,
    *,
    product: str | None = None,
    fixed: bool = False,
    settings: Settings | None = None,
) -> pl.LazyFrame:
    """Bars in [start, end), sorted by symbol then time within each file.

    `symbols` are raw CME symbols ("ESH7"); `product="ES"` instead selects every outright
    future of a product. Neither: all symbols. Dates are UTC days; integers are nanoseconds.
    `ts_event` is the bar's open, so a bar is known only at ts_event + its length.
    Prices are floats, or with `fixed=True` the stored integers in units of 1e-9.

    CME reuses symbols every ten years (ESH7 is March 2017 and March 2027): pass dates.
    """
    if schema not in BAR_SCHEMAS:
        raise ValueError(f"unknown schema {schema!r}; choose from {BAR_SCHEMAS}")
    if symbols is not None and product is not None:
        raise ValueError("pass symbols or product, not both")
    store = _store(settings)
    lo = _ns(start) if start is not None else None
    hi = _ns(end) if end is not None else None
    files = [
        store.path(schema, "", p.key)
        for p in store.parts(schema)
        if p.rows
        and (hi is None or day_ns(p.start) < hi)
        and (lo is None or day_ns(p.end) > lo)
    ]
    if not files:
        raise FileNotFoundError(f"no {schema} bars stored for {start}..{end} in {store.root}")
    out = pl.scan_parquet(files)
    if lo is not None:
        out = out.filter(pl.col("ts_event") >= lo)
    if hi is not None:
        out = out.filter(pl.col("ts_event") < hi)
    if symbols is not None:
        names = [symbols] if isinstance(symbols, str) else sorted(set(symbols))
        out = out.filter(pl.col("symbol").is_in(names))
    if product is not None:
        # The range lets Parquet skip row groups; the pattern leaves out spreads and options.
        out = out.filter(
            pl.col("symbol").is_between(pl.lit(product), pl.lit(product + "[")),
            pl.col("symbol").str.contains(f"^{re.escape(product)}[FGHJKMNQUVXZ][0-9]{{1,2}}$"),
        )
    if not fixed:
        out = out.with_columns(pl.col(PRICES) / 1e9)
    return out


def mbo_days(product: str, *, settings: Settings | None = None) -> list[dt.date]:
    """UTC days with stored order book messages."""
    return [p.start for p in _store(settings).parts("mbo", product) if p.rows]


def load_mbo_array(
    product: str, day: dt.date | str, *, settings: Settings | None = None
) -> np.ndarray:
    """One UTC day of messages of the product's highest-volume contract, in Databento's order.

    A structured array (fields as in Databento's MBO schema, prices in units of 1e-9), the
    input for numba loops. Days open with a snapshot of the resting orders (flag 32).
    """
    store = _store(settings)
    path = store.path("mbo", product, _day(day).isoformat())
    if not path.exists():
        raise FileNotFoundError(f"no MBO data stored for {product} on {day} in {store.root}")
    return db.DBNStore.from_file(path).to_ndarray()


def load_mbo(
    product: str, day: dt.date | str, *, settings: Settings | None = None
) -> pl.DataFrame:
    """`load_mbo_array` as a frame: integer ns timestamps, prices in units of 1e-9."""
    a = load_mbo_array(product, day, settings=settings)
    names = pl.Series(list("ABCFMNRT"), dtype=pl.Enum(list("ABCFMNRT")))
    letters = np.frombuffer(b"ABCFMNRT", "S1")

    def enum(name: str) -> pl.Series:
        return names.gather(np.searchsorted(letters, a[name])).alias(name)

    return pl.DataFrame(
        [
            pl.Series("ts_recv", a["ts_recv"].astype(np.int64)),
            pl.Series("ts_event", a["ts_event"].astype(np.int64)),
            enum("action"),
            enum("side"),
            *(pl.Series(c, a[c]) for c in ("price", "size", "order_id", "flags",
                                           "ts_in_delta", "sequence", "instrument_id")),
        ]
    )  # fmt: skip


def load_definitions(
    product: str, on: dt.date | str, *, settings: Settings | None = None
) -> pl.DataFrame:
    """Contract terms (tick size, expiry, ...) as known at the end of UTC day `on`.

    One row per symbol, futures and spreads of the product. Prices are in units of 1e-9,
    times in ns. `display_factor` is fixed point too.
    """
    on, store = _day(on), _store(settings)
    since = on - 7 * ONE_DAY  # full definitions are republished daily; skip delisted ones
    files = [
        store.path("definition", product, p.key)
        for p in store.parts("definition", product)
        if p.rows and p.start <= on and p.end > since
    ]
    if not files:
        raise FileNotFoundError(f"no {product} definitions stored for {on} in {store.root}")
    return (
        pl.scan_parquet(files)
        .filter(pl.col("ts_recv").is_between(day_ns(since), day_ns(on + ONE_DAY), closed="left"))
        .sort("ts_recv")
        .unique("raw_symbol", keep="last", maintain_order=True)
        .filter(pl.col("security_update_action") != "D")
        .sort("expiration", "raw_symbol")
        .collect()
    )


def _missing(parts: list[Part]) -> int:
    """Days between the first and last stored day that no file covers."""
    holes, reached = 0, parts[0].start
    for p in parts:
        holes += max(0, (p.start - reached).days)
        reached = max(reached, p.end)
    return holes


def coverage(*, settings: Settings | None = None) -> pl.DataFrame:
    """What is stored, one row per schema and product. `last` is inclusive."""
    groups: dict[tuple[str, str], list[Part]] = {}
    for p in _store(settings).parts():
        groups.setdefault((p.schema, p.product), []).append(p)
    return pl.DataFrame(
        [
            {
                "schema": schema,
                "product": product or "all",
                "first": parts[0].start,
                "last": max(p.end for p in parts) - ONE_DAY,
                "missing_days": _missing(parts),
                "lost_days": sum(p.state == "lost" for p in parts),
                "rows": sum(p.rows for p in parts),
                "gb": sum(p.bytes for p in parts) / GB,
            }
            for (schema, product), parts in groups.items()
        ],
        schema={
            "schema": pl.String,
            "product": pl.String,
            "first": pl.Date,
            "last": pl.Date,
            "missing_days": pl.Int64,
            "lost_days": pl.Int64,
            "rows": pl.Int64,
            "gb": pl.Float64,
        },
    )


def status(*, settings: Settings | None = None) -> dict[str, float | str | None]:
    """Disk use against the limit, with the weeks left at the recent rate of MBO growth."""
    settings = settings or load_settings()
    store = Store(settings.root)
    used, mbo = store.used_bytes(), store.parts("mbo")
    weekly = None
    if mbo:
        last = max(p.end for p in mbo)
        first = max(min(p.start for p in mbo), last - 28 * ONE_DAY)
        if (last - first).days >= 7:  # less than a week says little about growth
            weekly = sum(p.bytes for p in mbo if p.start >= first) / (last - first).days * 7
    left = settings.limit_bytes - used
    warning = ""
    if used >= settings.limit_bytes * 0.99:
        warning = "at the size limit: MBO downloads pause; raise LOCUTUS_DISK_LIMIT_GB or free space"
    elif used >= settings.warn_bytes:
        warning = "close to the size limit"
    return {
        "root": str(store.root),
        "used_gb": used / GB,
        "limit_gb": settings.limit_bytes / GB,
        "disk_free_gb": store.free_bytes() / GB,
        "mbo_gb_per_week": weekly / GB if weekly is not None else None,
        "weeks_left": max(0.0, left / weekly) if weekly else None,
        "warning": warning,
    }
