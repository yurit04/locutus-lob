# regenerator

Rebuilds the limit order book from market-by-order (MBO) messages: the best bid and offer, or any number
of price levels, after every exchange event that changed them. Compiled with numba; a busy ES session
(11 million book states, 10 levels) takes about two seconds.

```python
from assimilator import load_definitions, load_mbo_array
from regenerator import book_levels, top_of_book

messages = load_mbo_array("ES", day)
tick = 250_000_000                        # min_price_increment, from load_definitions
touch = top_of_book(messages, tick)       # polars frame: price, size and order count at the touch
levels = book_levels(messages, tick, depth=10, start=open_ns, end=close_ns)
levels.price[-1, 0]                       # the ten best bids of the last state, in ticks
```

The demo is
[`projects/astrometrics/notebooks/regenerator/00_book_replay.ipynb`](../../projects/astrometrics/notebooks/regenerator/00_book_replay.ipynb).
Rules and traps are in [`CLAUDE.md`](CLAUDE.md).
