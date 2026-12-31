# regenerator

Replays the order book from one day of market-by-order messages. It takes numpy message arrays and depends on
no other package here; `assimilator.load_mbo_array(product, day)` returns the format it expects
(fields `ts_recv, ts_event, order_id, price, size, flags, action, side`).

## Public API (`from regenerator import ...`)

- `top_of_book(messages, tick) -> DataFrame`: `ts_recv, ts_event, bid_px, bid_sz, bid_ct, ask_px, ask_sz,
  ask_ct`, one row per exchange event that changed any of them. Prices in units of 1e-9, null on an empty side.
- `book_levels(messages, tick, depth=10, start=None, end=None) -> Levels`: the best `depth` levels per side,
  one row per exchange event that changed any of them. `Levels` is a named tuple of arrays: `ts_recv`,
  `ts_event` (n), `price`, `size` (n x 2 x depth, int32; side 0 bid, 1 ask; best level first). Prices are in
  **ticks**; `MISSING` with size 0 marks a level that does not exist. `[start, end)` is in ns on `ts_recv`.
- `top_of_book_reference`, `book_levels_reference`: slow versions for tests.

`tick` is the contract's `min_price_increment` (1e-9 units). Prices off the tick raise `ValueError`.

## Traps

- Pass the whole day from its first message, even for a short window: the book starts from the snapshot.
- A state is known from its `ts_recv` on, never from `ts_event`. Several rows can share one `ts_recv`.
- The first row of a window is its first event, whether or not that event changed anything.
- `price` is int32 ticks: `price * tick` overflows silently. Use `price * (tick / 1e9)` for points, or cast
  to int64 first.
- Levels are prices with orders, so they can skip ticks (common in NQ, GC, SI).
- The book can be empty or crossed outside trading hours (before the open, in halts). Filter if it matters.
- Implied liquidity is not in MBO data: the real book can be tighter or deeper.
- `book_levels` uses 160 bytes a row at depth 10. Pass a window; a full NQ day is over 4 GB.

## Rules for changes

- Both replays share `_apply`, the only place that changes the book. Any change needs the reference tests
  (`tests/test_replay.py`), and `pytest -m live projects/astrometrics` compares the touch with Databento's own.
