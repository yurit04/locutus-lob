"""One stored day of order book messages, with what a replay needs."""

from __future__ import annotations

import datetime as dt

import numpy as np
import polars as pl
from assimilator import load_definitions, load_mbo_array

OPEN, CLOSE = dt.time(14, 30), dt.time(21)  # UTC: the US cash equity session in winter


def stored_session(product: str, day: dt.date) -> tuple[np.ndarray, int, int, int]:
    """Messages of the UTC day, the tick (1e-9 units), and 14:30 and 21:00 UTC in ns."""
    messages = load_mbo_array(product, day)
    contract = int(messages["instrument_id"][0])
    terms = load_definitions(product, day).filter(pl.col("instrument_id") == contract)
    start, end = (
        int(dt.datetime.combine(day, t, dt.UTC).timestamp()) * 10**9 for t in (OPEN, CLOSE)
    )
    return messages, int(terms["min_price_increment"][0]), start, end
