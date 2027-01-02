"""Which quotes of the exchange's history count as offers."""

from __future__ import annotations

import polars as pl
from five_of_twelve._history import tradable


def test_only_two_sided_quotes_before_the_close_can_be_hit():
    rows = [
        (60, 0.50, 0.51),
        (60, 0.99, 0.99),  # no seller: the history repeats the bid
        (60, 1 - 0.99, 0.01),  # no buyer, with the rounding noise of the stored data
        (60, 0.0, 0.0),  # no book
        (60, 0.99, 0.98),  # crossed
        (300, 0.98, 0.99),  # at the close
    ]
    quotes = pl.DataFrame(rows, schema=["ts_known", "bid", "ask"], orient="row").with_columns(
        close=pl.lit(300)
    )
    assert tradable(quotes).rows() == [(60, 0.50, 0.51, 300)]
