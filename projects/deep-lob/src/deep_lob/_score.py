"""How good a set of forecasts is, per product and day."""

from __future__ import annotations

import numpy as np
import polars as pl
from sklearn.metrics import f1_score

from ._dataset import FEATURES, Split
from ._labels import DOWN, FLAT, UP


def scores(split: Split, rows: np.ndarray, prob: np.ndarray, delays_ms: list[int]) -> pl.DataFrame:
    """One row per product-day.

    `move{d}` is the average mid move in ticks in the direction called, from d ms after the call to the
    horizon, over calls of up or down; compare it with `half_spread`, what crossing the spread costs.
    """
    out = []
    call = prob.argmax(1)
    for g, (product, day) in enumerate(split.groups):
        at = split.group[rows] == g
        y, p, c, r = split.y[rows[at]], prob[at], call[at], rows[at]
        directional = c != FLAT
        sign = np.where(c == UP, 1, -1)[directional]
        record = {
            "product": product, "day": day, "windows": len(y),
            "down": (y == DOWN).mean(), "flat": (y == FLAT).mean(), "up": (y == UP).mean(),
            "accuracy": (c == y).mean(),
            "macro_f1": f1_score(y, c, labels=[DOWN, FLAT, UP], average="macro", zero_division=0),
            "log_loss": -np.log(np.maximum(p[np.arange(len(y)), y], 1e-12)).mean(),
            "calls": directional.mean(),
            "half_spread": split.features[r[directional], FEATURES.index("spread")].mean() / 2
            if directional.any() else None,
        }  # fmt: skip
        for j, ms in enumerate(delays_ms):
            moves = split.later[r[directional], j] * sign
            record[f"move{ms}"] = moves.mean() if directional.any() else None
        out.append(record)
    # Without a single call these are all null, and need their type to be joined to other tables.
    maybe = ["half_spread", *(f"move{ms}" for ms in delays_ms)]
    return pl.DataFrame(out, infer_schema_length=None).with_columns(pl.col(maybe).cast(pl.Float64))
