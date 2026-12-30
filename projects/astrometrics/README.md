# astrometrics

A first look at the CME futures data in `assimilator`'s store, and the home of the core packages' demo
notebooks.

- [`notebooks/assimilator/00_data_access_and_eda.ipynb`](notebooks/assimilator/00_data_access_and_eda.ipynb):
  how to read bars, contract terms and order book messages; then volume, volatility, rolls,
  correlations, order lifetimes, the touch, and first order-flow signals.
- `src/astrometrics/`: the helpers behind it. `top_of_book` (numba) is tested against a slow reference and,
  with `pytest -m live`, against Databento's own top of book.

The committed notebook ran on a sample (daily bars of 2026, other bars of December 2026, MBO of 2026-12-29).
Run it again on the full store with `uv run jupyter lab`; it picks up the latest stored day.
The findings are descriptive: no fees, no queue model, one day.
