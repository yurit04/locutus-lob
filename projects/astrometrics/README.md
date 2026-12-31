# astrometrics

A first look at the CME futures data in `assimilator`'s store, and the home of the core packages' demo
notebooks.

- [`notebooks/assimilator/00_data_access_and_eda.ipynb`](notebooks/assimilator/00_data_access_and_eda.ipynb):
  how to read bars, contract terms and order book messages; then volume, volatility, rolls,
  correlations, order lifetimes, the touch, and first order-flow signals.
- [`notebooks/regenerator/00_book_replay.ipynb`](notebooks/regenerator/00_book_replay.ipynb): the book replayed
  to ten levels, and what depth looks like in four products.
- `src/astrometrics/`: the helpers behind them. `pytest -m live` compares the replayed touch with Databento's own.

The committed `assimilator` notebook ran on a sample (daily bars of 2026, other bars of December 2026, MBO of 2026-12-29).
Run it again on the full store with `uv run jupyter lab`; it picks up the latest stored day.
The findings are descriptive: no fees, no queue model, one day.
