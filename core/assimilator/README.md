# assimilator

Databento CME futures data (`GLBX.MDP3`) on your disk: bars for every symbol since 2010, order book
messages (MBO) for 15 products, and contract terms. It downloads only what the subscription covers,
keeps the store current and reads it back with polars and numpy.

## Set up (macOS)

1. Put the API key where both your shell and the background job find it:

   ```bash
   mkdir -p ~/.config/locutus && touch ~/.config/locutus/databento.env && chmod 600 ~/.config/locutus/databento.env && open -e ~/.config/locutus/databento.env
   ```

   Add one line and save: `DATABENTO_API_KEY=db-...`. The same file takes the optional settings below.

2. Check sizes, then download. MBO goes first, because each day that passes drops out of the plan's
   one-month window. Every command can be interrupted and repeated.

   ```bash
   uv run assimilate estimate
   caffeinate -i uv run assimilate backfill definitions mbo
   caffeinate -i uv run assimilate backfill bars
   ```

3. Keep it current, at login and daily at 10:10 local time:

   ```bash
   uv run assimilate install-job
   ```

   The job runs its own copy of the package, outside the repo, because macOS hides Documents,
   Desktop and Downloads from background jobs. After pulling changes to `assimilator`, run
   `install-job` again to refresh the copy. Install once the backfill is done: the job starts at
   once, and only one process can write to the store.

   Log: `~/Library/Logs/locutus/assimilate.log`. Remove with `uv run assimilate uninstall-job`.

`uv run assimilate status` shows what is stored and how long the space will last.

| Setting | Default | |
|---|---|---|
| `LOCUTUS_DATA_ROOT` | `~/market_data` | where the data goes, e.g. an external drive |
| `LOCUTUS_DISK_LIMIT_GB` | 250 | backfills stop here; the daily job then pauses MBO but not bars |
| `LOCUTUS_WORKERS` | 6 | parallel downloads |

## Read

```python
from assimilator import load_definitions, load_mbo, scan_bars

scan_bars("ohlcv-1m", product="ES", start="2026-12-01", end="2026-12-30").collect()
load_mbo("ES", "2026-12-29")
load_definitions("ES", "2026-12-29")
```

[`CLAUDE.md`](CLAUDE.md) documents the full API and the traps in the data; design choices are in
[`docs/decisions/0002`](../../docs/decisions/0002-databento-data-layer.md).

## Safeguards

- A download is refused unless Databento quotes exactly $0 for it.
- Every file's record count is checked against Databento's, and files appear only when complete.
- Nothing is ever deleted except temporary downloads.
- MBO days that left the plan's window before they were fetched are listed as lost, not hidden.

Live tests (free requests only): `uv run pytest -m live`.
