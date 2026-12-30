# assimilator

Owns the Databento CME data (`GLBX.MDP3`): downloads it, keeps it current and reads it. Other packages
use only the names below and never open files in the store.

## Store

`$LOCUTUS_DATA_ROOT/databento/GLBX.MDP3/` (default root `~/market_data`):

```
bars/<ohlcv-1d|1h|1m>/<YYYY-MM>.parquet, bars/ohlcv-1s/<YYYY-MM-DD>.parquet   every symbol
definitions/<product>/<YYYY>.parquet
mbo/<product>/<YYYY-MM-DD>.dbn.zst       Databento's original file, highest-volume contract
manifest.sqlite                          what each file covers; the readers and `update` rely on it
```

Files hold complete UTC days only. Never edit files or the manifest by hand.

## Public API (`from assimilator import ...`)

Reading (local only, never the network):

- `scan_bars(schema, symbols=None, start=None, end=None, *, product=None, fixed=False) -> LazyFrame`:
  columns `symbol, instrument_id, ts_event, open, high, low, close, volume`. `[start, end)`; dates are
  UTC days, integers are ns. `product="ES"` selects outright futures only. Prices are floats, or 1e-9
  integers with `fixed=True`. `ts_event` is the bar's **open**.
- `load_mbo_array(product, day) -> ndarray`: structured array for numba. `load_mbo(product, day) ->
  DataFrame`: same data as a frame. `mbo_days(product) -> list[date]`.
- `load_definitions(product, on) -> DataFrame`: contract terms known at the end of day `on`, one row
  per symbol (futures and spreads); `min_price_increment` is the tick in 1e-9 units.
- `coverage() -> DataFrame`, `status() -> dict`: what is stored, disk use, weeks left.

Writing (needs `DATABENTO_API_KEY`):

- `backfill(kinds, *, schemas, since)`, `update()`: both return a `Report`. `estimate() -> DataFrame`.
- `connect() -> Client`: the guarded client, for live tests. `NotFreeError`: a request was refused.

Every function takes `settings=` (see `Settings`, `load_settings`). Constants: `DATASET`,
`BAR_SCHEMAS`, `MBO_PRODUCTS`.

## Traps

- CME reuses symbols after ten years and instrument ids much sooner. Always filter by date; join on
  `(instrument_id, day)`, never on `instrument_id` alone.
- MBO has two clocks: `ts_event` (exchange) and `ts_recv` (Databento's capture). Act on `ts_recv`.
- MBO days open with a clear and a snapshot (flag 32); do not count those as order arrivals.
- The MBO contract changes at a roll: read the contract from `instrument_id`, per day.
- MBO excludes implied liquidity.

## Rules for changes

- Every download goes through `Client.fetch`, which refuses anything not quoted at exactly $0 and
  checks the record count. Do not add another path to the API.
- Do not start a full backfill without asking the user: it is hours long and tens of GB.
- Bars take symbols from the stored daily bars, so `ohlcv-1d` always loads first.
