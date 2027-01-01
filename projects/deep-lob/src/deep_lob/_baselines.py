"""Simple rivals: multinomial logistic regressions on the past move, and on a few book features."""

from __future__ import annotations

import datetime as dt

import numpy as np
from sklearn.linear_model import LogisticRegression

from ._config import Config
from ._dataset import FEATURES, Split, path


def scales(cfg: Config, product: str, days: list[dt.date], k: int | str) -> np.ndarray:
    """Typical size of each input for the product, from the training days: past move, then features.

    The root mean square, not the deviation: a spread that is nearly always one tick has almost none.
    """
    rows = []
    for day in days:
        with np.load(path(cfg, product, day)) as f:
            rows.append(np.column_stack([f[f"past_{k}"], f["features"]]))
    size = np.sqrt(np.nanmean(np.concatenate(rows).astype(np.float64) ** 2, axis=0))
    size[1 + FEATURES.index("activity")] = 1  # kept as it is: its level is what tells products apart
    return np.where(size > 0, size, 1)


def design(split: Split, rows: np.ndarray, scale: dict[str, np.ndarray], full: bool) -> np.ndarray:
    """Inputs and their absolute values, which tell flat from moving. `full` adds the book features."""
    raw = np.column_stack([split.past[rows], split.features[rows]])
    by_group = np.array([scale[p] for p, _ in split.groups])
    z = raw / by_group[split.group[rows]]
    if not full:
        return np.column_stack([z[:, 0], np.abs(z[:, 0])])
    positive = {1 + FEATURES.index(name) for name in ("spread", "activity")}
    signed = [i for i in range(z.shape[1]) if i not in positive]
    return np.column_stack([z, np.abs(z[:, signed])])


def fit_logistic(x: np.ndarray, y: np.ndarray) -> LogisticRegression:
    return LogisticRegression(max_iter=1000).fit(x, y)


def probabilities(model: LogisticRegression, x: np.ndarray) -> np.ndarray:
    """n x 3, with zero for a class the training days never had."""
    out = np.zeros((len(x), 3))
    out[:, model.classes_] = model.predict_proba(x)
    return out
