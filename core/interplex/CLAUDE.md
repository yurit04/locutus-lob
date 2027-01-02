# interplex

Owns the data of crypto up/down contracts and the markets behind them: the settlement index, contract quotes
(Polymarket US), contract trades (Kalshi), and live order books of four exchanges, a Bitcoin
perpetual and Polymarket US. Other packages use only the names below and never open files in the store. It contains
no order code.

## Store

`$LOCUTUS_DATA_ROOT/interplex/` (default root `~/market_data`):

```
index/<asset>/<day>.parquet                the settlement average, every second
quotes/<asset>-<horizon>/<day>.parquet     one bid/ask a minute
kalshi/KXBTC15M/<day>.parquet              every trade
live/<feed>/<day>/<HHMMSS.ffffff>.zst      one file per connection: `<receive ns>\t<raw message>` lines
```

Days are UTC. History holds complete days only, and a file's presence means the day is there.

## Public API (`from interplex import ...`)

Reading (local only). `start` and `end` are UTC dates or integer ns, `[start, end)`; times are ns:

- `load_index(asset, start, end)`: `ts, avg, fresh`. `avg` is the mean of the 60 index prices in
  `(ts - 60 s, ts]`, **not the price**.
- `load_windows(asset, horizon, start, end)`: `window, close, strike, settle, up`. Exact outcomes.
- `load_quotes(asset, horizon, start, end)`: `window, ts_label, ts_known, bid, ask` of Up.
- `load_kalshi_trades(start, end)`: `window, ts, price, size, side`.
- `load_books(feed, start, end, every=100 ms, depth=10) -> Books`: arrays `ts, age, price, size`; the book as
  received by each grid time. `age` is -1 without a valid book. Rows before a connection's first message are NaN.
- `load_trades(feed, start, end)`: `ts_recv, ts, price, size, side`; contract feeds add `window`.
- `feed` is one of `EXCHANGES` (spot, the sources of the index), of `PERPETUALS` (`coinbase-perp`, Coinbase's US
  perpetual, recorded since 2 January 2027, sizes in BTC), or of `CONTRACTS` (`polymarket-5m`, `polymarket-15m`): the book of the BTC window
  open at that moment, in prices of Up. Buying Down at p is selling Up at 1 - p, so hit the bid.
- `gaps(feed, start, end, longest=5)`: stretches without data. `status()`: what is stored.

`side` is always the taker's: +1 bought (Up), -1 sold.

Writing: `backfill(kind, start, end, asset=, horizon=, settings=)` with `kind` `index`, `quotes` or `kalshi`;
`record(settings, seconds=None)`. Command line: `interplex backfill | record | status | install-job |
uninstall-job`. Ask before installing the job: it records around the clock.

Constants: `ASSETS`, `HORIZONS`, `EXCHANGES`, `PERPETUALS`, `CONTRACTS`. Settings: `Settings`, `load_settings`.

## Traps

- **Quote labels are a minute early.** A point labelled 12:00 is the last one before 12:01. Use `ts_known`.
- Quotes start at the end of a window's first minute. There is none at or before the open.
- **Equal bid and ask in `load_quotes` is not a price on both sides.** With one side of the book empty the history
  repeats the other (0.99 and 0.99: nobody sells), and it has 0 and 0 when there was no book. Drop both to trade.
- Strike and settlement are the average stamped one second **before** the window's start and end. A tie is Up.
- Act on `ts_recv`, never on a venue's own time. The public index shows a value 1 to 2 s after its stamp.
- Coinbase reports the resting side of a trade; the readers turn it into the taker's.
- Kraken sends 100 levels; levels that fall out of range must be dropped, which `load_books` does.
- The public REST book of Polymarket US can be about 40 s old. Never use it as live data.
- A contract's book often has one side only once its outcome is clear: the missing side is NaN with `age` >= 0.
  `age` is -1 for about 0.3 s after a window opens, until its first book arrives.

## Recorder

- Polymarket US is recorded only if its key is in `~/.config/locutus/polymarket.env` (mode 600):
  `POLYMARKET_KEY_ID=...` and `POLYMARKET_SECRET_KEY=...`. The same key could trade: never print it.
- It pauses when the store passes `LOCUTUS_INTERPLEX_LIMIT_GB` (default 100) or the disk has under 20 GB free.
  Nothing is ever deleted.
- A file must stay replayable alone: open every connection with the feed's own snapshot.

## Rules for changes

- Keep public requests at 10 a second or less (Polymarket US allows 20 per address) and Kalshi at 3.
- A change to the replay needs `tests/test_recording.py`, which compares it with a slow reference.
- Ask before starting a Kalshi backfill of several days: one window has over 12,000 trades.
