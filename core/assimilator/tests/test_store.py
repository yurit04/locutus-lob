"""Backfill, update and readers against a fake Databento."""

from __future__ import annotations

import datetime as dt
import logging

import polars as pl
import pytest
from assimilator import (
    BAR_SCHEMAS,
    Settings,
    backfill,
    coverage,
    load_definitions,
    load_mbo,
    load_mbo_array,
    mbo_days,
    scan_bars,
    status,
    update,
)
from assimilator._client import Client
from assimilator._convert import DAY_NS as DAY
from assimilator._convert import day_ns as ns
from assimilator._store import BusyError, Store, partitions

D = dt.date


@pytest.fixture
def cfg(tmp_path):
    return Settings(root=tmp_path / "GLBX", products=("ES", "ZN"), workers=3, keep_free_bytes=0)


def run(api, cfg, *kinds, **kw):
    return backfill(kinds or ("definitions", "mbo", "bars"), settings=cfg, client=Client(api, backoff=0, rate=1e9), **kw)


def run_update(api, cfg):
    return update(settings=cfg, client=Client(api, backoff=0, rate=1e9))


def test_partitions_cover_the_range_without_overlap():
    for schema in ("ohlcv-1d", "ohlcv-1s", "definition"):
        parts = partitions(schema, D(2025, 12, 30), D(2026, 2, 2))
        assert parts[0][1] <= D(2025, 12, 30) and parts[-1][2] >= D(2026, 2, 2)
        assert all(a[2] == b[1] for a, b in zip(parts, parts[1:]))
    assert [p[0] for p in partitions("ohlcv-1m", D(2025, 12, 30), D(2026, 2, 2))] == [
        "2025-12", "2026-01", "2026-02",
    ]  # fmt: skip


def test_full_backfill_and_readers(api, cfg):
    assert run(api, cfg).ok
    for schema in BAR_SCHEMAS:
        bars = scan_bars(schema, settings=cfg).collect()
        assert len(bars) == api.get_record_count("", schema, "", "", api.first, api.end)
        assert bars["ts_event"].dtype == pl.Int64
    one = scan_bars("ohlcv-1d", "ESZ6", "2026-11-12", "2026-11-13", settings=cfg).collect()
    assert one.select("ts_event", "open", "close").rows() == [(ns(D(2026, 11, 12)), 6007.0, 6007.0)]
    fixed = scan_bars("ohlcv-1d", "ESZ6", "2026-11-12", "2026-11-13", fixed=True, settings=cfg)
    assert fixed.collect()["high"].to_list() == [6007 * 10**9 + 5]
    assert not list(cfg.root.rglob("*.tmp")) and not list((cfg.root / ".staging").iterdir())


def test_reused_instrument_id_gets_the_symbol_of_its_day(api, cfg):
    run(api, cfg, "bars")
    for schema in BAR_SCHEMAS:
        bars = scan_bars(schema, settings=cfg).filter(pl.col("instrument_id") == 7).collect()
        early = bars.filter(pl.col("ts_event") < ns(api.reuse))
        late = bars.filter(pl.col("ts_event") >= ns(api.reuse))
        assert early["symbol"].unique().to_list() == ["ESZ6"]
        assert late["symbol"].unique().to_list() == ["NQH7"]


def test_finer_bars_need_no_symbol_lookups(api, cfg):
    run(api, cfg, "bars", schemas=["ohlcv-1d"])
    api.resolved.clear()
    run(api, cfg, "bars", schemas=["ohlcv-1h", "ohlcv-1s"])
    assert api.resolved == []


def test_finer_bars_alone_look_symbols_up(api, cfg):
    run(api, cfg, "bars", schemas=["ohlcv-1h"])
    assert set(scan_bars("ohlcv-1h", settings=cfg).collect()["symbol"]) == {"ESZ6", "NQH7", "ESH7-ESM7"}


def test_product_selects_outright_futures_only(api, cfg):
    run(api, cfg, "bars", schemas=["ohlcv-1d"])
    assert set(scan_bars("ohlcv-1d", product="ES", settings=cfg).collect()["symbol"]) == {"ESZ6"}


def test_second_run_downloads_nothing(api, cfg):
    run(api, cfg)
    api.downloads.clear()
    assert run(api, cfg).files == 0
    assert run_update(api, cfg).files == 0
    assert api.downloads == []


def test_update_appends_only_the_new_days(api, cfg):
    run(api, cfg)
    api.end = D(2026, 12, 5)
    api.downloads.clear()
    assert run_update(api, cfg).ok
    assert {start for _, _, start, _ in api.downloads} <= {"2026-12-03", "2026-12-04"}
    for schema in BAR_SCHEMAS:
        bars = scan_bars(schema, settings=cfg).collect()
        assert len(bars) == api.get_record_count("", schema, "", "", api.first, api.end)
        assert bars.select("symbol", "ts_event").is_duplicated().sum() == 0
    assert mbo_days("ES", settings=cfg)[-1] == D(2026, 12, 4)
    assert run(api, cfg).files == 0  # an extended file counts as complete


def test_update_before_backfill_does_nothing(api, cfg):
    assert run_update(api, cfg).files == 0
    assert api.downloads == []


def test_earlier_start_rebuilds_partial_month(api, cfg):
    run(api, cfg, "bars", schemas=["ohlcv-1d"], since=D(2026, 11, 20))
    run(api, cfg, "bars", schemas=["ohlcv-1d"])
    bars = scan_bars("ohlcv-1d", settings=cfg).collect()
    assert len(bars) == api.get_record_count("", "ohlcv-1d", "", "", api.first, api.end)


def test_pending_day_is_left_for_later(api, cfg):
    api.pending = D(2026, 12, 1)
    run(api, cfg)
    assert coverage(settings=cfg)["last"].max() == D(2026, 11, 30)


def test_any_price_is_refused_before_the_download(api, cfg):
    api.price = 0.000001
    report = run(api, cfg)
    assert report.files == 0 and "quoted at $1e-06" in report.stopped
    assert api.downloads == []


def test_truncated_download_is_retried(api, cfg):
    api.break_next = 2
    assert run(api, cfg, "bars", schemas=["ohlcv-1d"]).ok
    bars = scan_bars("ohlcv-1d", settings=cfg).collect()
    assert len(bars) == api.get_record_count("", "ohlcv-1d", "", "", api.first, api.end)


def test_failed_file_is_reported_and_fetched_by_the_next_run(api, cfg):
    api.break_next = 100
    failed = run(api, cfg, "bars", schemas=["ohlcv-1d"]).failed
    assert sorted(failed) == ["ohlcv-1d/2026-11", "ohlcv-1d/2026-12"]
    api.break_next = 0
    report = run(api, cfg, "bars", schemas=["ohlcv-1d"])
    assert report.ok and report.files == 2


def test_interrupted_run_resumes(api, cfg, monkeypatch):
    real, calls = api.get_range, []

    def interrupt(**kw):
        calls.append(kw)
        if len(calls) == 4:
            raise KeyboardInterrupt
        return real(**kw)

    monkeypatch.setattr(api, "get_range", interrupt)
    with pytest.raises(KeyboardInterrupt):
        run(api, cfg, "bars", schemas=["ohlcv-1d", "ohlcv-1s"])
    done = len(Store(cfg.root).parts())
    monkeypatch.undo()
    report = run(api, cfg, "bars", schemas=["ohlcv-1d", "ohlcv-1s"])
    assert report.ok and done >= 3 and len(Store(cfg.root).parts()) == 2 + 23  # months + days


def test_size_limit_stops_and_keeps_the_newest_bars(api, cfg):
    run(api, cfg, "bars", schemas=["ohlcv-1d"])
    used = Store(cfg.root).used_bytes()
    tight = Settings(root=cfg.root, limit_bytes=used + 25_000, workers=1, keep_free_bytes=0)
    report = run(api, tight, "bars", schemas=["ohlcv-1s"])
    assert "size limit" in report.stopped and report.files
    row = coverage(settings=cfg).row(by_predicate=pl.col("schema") == "ohlcv-1s", named=True)
    assert row["last"] == D(2026, 12, 2) and row["first"] > api.first
    biggest = max(p.bytes for p in Store(cfg.root).parts())
    assert Store(cfg.root).used_bytes() <= tight.limit_bytes + biggest  # sizes are estimates


def test_at_the_limit_update_pauses_mbo_but_not_bars(api, cfg):
    run(api, cfg)
    api.end = D(2026, 12, 4)
    full = Settings(root=cfg.root, products=cfg.products, limit_bytes=1, keep_free_bytes=0)
    report = run_update(api, full)
    assert "size limit" in report.stopped
    last = dict(coverage(settings=cfg).group_by("schema").agg(pl.col("last").max()).iter_rows())
    assert last["ohlcv-1s"] == D(2026, 12, 3) and last["mbo"] == D(2026, 12, 2)
    assert status(settings=full)["warning"]


def test_free_disk_space_is_respected_even_by_update(api, cfg):
    run(api, cfg, "bars", schemas=["ohlcv-1d"])
    api.end = D(2026, 12, 4)
    full = Settings(root=cfg.root, keep_free_bytes=10**18)
    assert "left free" in run_update(api, full).stopped


def test_mbo_days_that_left_the_window_are_reported_as_lost(api, cfg):
    api.free_mbo_from = D(2026, 11, 20)
    first = run(api, cfg, "mbo")
    assert first.ok and first.lost == []  # before the first stored day: never ours to lose
    assert mbo_days("ES", settings=cfg)[0] == D(2026, 11, 20)
    api.end, api.free_mbo_from = D(2026, 12, 10), D(2026, 12, 7)
    report = run_update(api, cfg)
    assert "ES 2026-12-03" in report.lost and "ES 2026-12-07" not in report.lost
    assert coverage(settings=cfg)["lost_days"].to_list() == [3, 3]  # the 5th is a Saturday
    assert run_update(api, cfg).lost == []  # reported once


def test_mbo_readers(api, cfg):
    run(api, cfg, "mbo")
    a = load_mbo_array("ES", "2026-11-12", settings=cfg)
    f = load_mbo("ES", D(2026, 11, 12), settings=cfg)
    assert a["action"].tolist() == [b"R", b"A", b"T"]
    assert f["action"].to_list() == ["R", "A", "T"] and f["side"].to_list() == ["N", "B", "A"]
    assert f["ts_recv"][0] == ns(D(2026, 11, 12)) + 9 and f["price"][1] == 6001 * 10**9
    with pytest.raises(FileNotFoundError):
        load_mbo("ES", "2026-11-14", settings=cfg)  # a Saturday


def test_definitions(api, cfg):
    run(api, cfg, "definitions")
    row = load_definitions("ES", "2026-11-12", settings=cfg).row(0, named=True)
    assert row["raw_symbol"] == "ESZ6" and row["min_price_increment"] == 250_000_000
    assert row["expiration"] == ns(D(2026, 12, 18)) and row["activation"] is None
    assert row["ts_recv"] < ns(D(2026, 11, 12)) + DAY


def test_one_writer_at_a_time(api, cfg):
    with Store(cfg.root).lock(), pytest.raises(BusyError):
        run(api, cfg)


def test_key_never_reaches_the_log(api, cfg, caplog, monkeypatch):
    key = "db-" + "s3cret" * 4 + "abcde"
    monkeypatch.setenv("DATABENTO_API_KEY", key)
    api.break_next = 100
    with caplog.at_level(logging.DEBUG):
        run(api, cfg, "bars")
    assert caplog.text and key not in caplog.text
