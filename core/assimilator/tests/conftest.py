"""An in-memory Databento: the same methods the client calls, writing real DBN files."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from types import SimpleNamespace

import databento_dbn as dbn
import pytest
import zstandard

DAY = 86_400_000_000_000
EPOCH = dt.date(1970, 1, 1)
STEP = {"ohlcv-1d": DAY, "ohlcv-1h": DAY // 24, "ohlcv-1m": DAY // 48, "ohlcv-1s": DAY // 96}
RTYPE = {
    "ohlcv-1d": dbn.RType.OHLCV_1D,
    "ohlcv-1h": dbn.RType.OHLCV_1H,
    "ohlcv-1m": dbn.RType.OHLCV_1M,
    "ohlcv-1s": dbn.RType.OHLCV_1S,
}
RECORD_BYTES = {"mbo": 56, "definition": 520}


def ns(day: dt.date) -> int:
    return (day - EPOCH).days * DAY


def day_of(value) -> dt.date:
    return value if isinstance(value, dt.date) else dt.date.fromisoformat(str(value)[:10])


class FakeDatabento:
    """Instrument 7 is ESZ6 until `reuse`, then the id is reused for NQH7."""

    def __init__(self, first: dt.date, end: dt.date, reuse: dt.date = dt.date(2026, 11, 20)):
        self.first, self.end, self.reuse = first, end, reuse
        self.free_mbo_from = first
        self.pending: dt.date | None = None
        self.break_next = 0  # truncate this many of the next downloads
        self.price = 0.0
        self.downloads: list[tuple[str, str, str, str]] = []
        self.resolved: list[tuple[int, ...]] = []
        self.metadata = self.timeseries = self.symbology = self

    # metadata
    def get_dataset_range(self, dataset):
        span = {"start": f"{self.first}T00:00:00.000000000Z", "end": f"{self.end}T13:50:00.000000000Z"}
        return {"schema": {s: span for s in (*STEP, "definition", "mbo")}}

    def get_dataset_condition(self, dataset, start_date, end_date):
        days = (start_date + dt.timedelta(days=i) for i in range((end_date - start_date).days + 1))
        return [
            {"date": str(d), "condition": "pending" if self.pending and d >= self.pending else "available"}
            for d in days
        ]

    def get_cost(self, dataset, schema, symbols, stype_in, start, end):
        if schema == "mbo" and day_of(start) < self.free_mbo_from:
            return 1.06
        return self.price

    def get_record_count(self, dataset, schema, symbols, stype_in, start, end):
        return len(self._records(schema, day_of(start), day_of(end)))

    def get_billable_size(self, dataset, schema, symbols, stype_in, start, end):
        n = self.get_record_count(dataset, schema, symbols, stype_in, start, end)
        return n * RECORD_BYTES.get(schema, 56)

    # symbology
    def resolve(self, dataset, symbols, stype_in, stype_out, start_date, end_date):
        self.resolved.append(tuple(symbols))
        spans = {
            7: [(self.first, self.reuse, "ESZ6"), (self.reuse, self.end, "NQH7")],
            8: [(self.first, self.end, "ESH7-ESM7")],
        }
        return {"result": {
            str(i): [{"d0": str(a), "d1": str(b), "s": s} for a, b, s in spans[i]] for i in symbols
        }}  # fmt: skip

    # timeseries
    def get_range(self, dataset, schema, symbols, stype_in, start, end, path):
        self.downloads.append((schema, str(symbols), start, end))
        records = self._records(schema, day_of(start), day_of(end))
        if self.break_next:
            self.break_next -= 1
            records = records[:-1]
        head = dbn.Metadata(
            dataset=dataset,
            start=ns(day_of(start)),
            end=ns(day_of(end)),
            stype_in=dbn.SType.from_str(stype_in),
            stype_out=dbn.SType.INSTRUMENT_ID,
            schema=dbn.Schema.from_str(schema),
            symbols=[symbols] if isinstance(symbols, str) else list(symbols),
        )
        raw = bytes(head) + b"".join(bytes(r) for r in records)
        Path(path).write_bytes(zstandard.compress(raw))
        return SimpleNamespace()

    def _records(self, schema: str, start: dt.date, end: dt.date) -> list:
        days = [start + dt.timedelta(days=i) for i in range((end - start).days)]
        days = [d for d in days if self.first <= d < self.end and d.weekday() != 5]
        out: list = []
        for d in days:
            if schema == "mbo":
                out += [
                    dbn.MBOMsg(1, 7, ns(d) + i, i, (6000 + i) * 10**9, 1 + i, a, s, ns(d) + i + 9)
                    for i, (a, s) in enumerate(
                        [(dbn.Action.CLEAR, dbn.Side.NONE), (dbn.Action.ADD, dbn.Side.BID),
                         (dbn.Action.TRADE, dbn.Side.ASK)]
                    )
                ]  # fmt: skip
            elif schema == "definition":
                out += [
                    dbn.InstrumentDefMsg(
                        1, 7, ns(d), ns(d), 250_000_000, 10**9, "ESZ6", "ES", "FUT",
                        dbn.InstrumentClass.FUTURE, dbn.SecurityUpdateAction.ADD,
                        expiration=ns(dt.date(2026, 12, 18)), currency="USD",
                    )
                ]  # fmt: skip
            else:
                for t in range(ns(d), ns(d) + DAY, STEP[schema]):
                    for iid in (7, 8):
                        px = (6000 + iid) * 10**9
                        out.append(
                            dbn.OHLCVMsg(RTYPE[schema], 1, iid, t, px, px + 5, px - 5, px, 10)
                        )
        return out


@pytest.fixture
def api():
    return FakeDatabento(dt.date(2026, 11, 10), dt.date(2026, 12, 3))
