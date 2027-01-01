"""The network has the paper's size, finds a planted signal and nothing in noise."""

from __future__ import annotations

import datetime as dt

import numpy as np
import polars as pl
import pytest
import torch
from deep_lob import (
    DeepLOB,
    Split,
    Windows,
    design,
    fit,
    fit_logistic,
    predict,
    probabilities,
    scores,
    spread_out,
)
from deep_lob._train import time_epoch

SETTINGS = {
    "lookback": 100, "batch": 64, "half_precision": False, "learning_rate": 0.002, "adam_epsilon": 1e-8, "patience": 2,
    "max_epochs": 2, "windows_per_day": 3000, "eval_windows_per_day": 1000,
}  # fmt: skip


def made_up(planted: bool, seed: int, n: int = 6000) -> Split:
    """Slowly changing noise, as book states are; if planted, the class follows the touch imbalance."""
    rng = np.random.default_rng(seed)
    x = rng.normal(size=(n, 40)).astype(np.float32)
    for i in range(1, n):
        x[i] = 0.95 * x[i - 1] + np.sqrt(1 - 0.95**2) * x[i]
    signal = x[:, 3] - x[:, 1]
    y = np.digitize(signal, np.quantile(signal, [1 / 3, 2 / 3]))
    y = y if planted else rng.permutation(y)
    later = np.tile(signal[:, None], 3).astype(np.float32)
    feats = np.column_stack([signal, signal, np.full(n, 2.0), signal, np.ones(n)]).astype(np.float32)
    ends = np.arange(99, n)
    return Split(x, y, signal, feats, later, np.zeros(n, int), ends, [("XX", dt.date(2026, 1, 5))])


def test_size_and_shape_match_the_paper():
    model = DeepLOB()
    count = sum(p.numel() for p in model.parameters())
    assert count - 4 * 64 == 60_691  # PyTorch's LSTM has a second, redundant set of 256 biases
    assert model.levels(torch.zeros(2, 1, 100, 40)).shape == (2, 16, 100, 1)
    assert model(torch.zeros(2, 100, 40)).shape == (2, 3)


@pytest.mark.parametrize("planted", [True, False])
def test_learns_a_planted_signal_and_nothing_from_noise(planted):
    train, check, test = (made_up(planted, s) for s in range(3))
    model, history = fit(train, check, SETTINGS, 0, "log_loss", dev="cpu", log=lambda s: None)
    prob = predict(model, Windows(test, 100, "cpu"), test.ends)
    accuracy = (prob.argmax(1) == test.y[test.ends]).mean()
    assert accuracy > 0.7 if planted else abs(accuracy - 1 / 3) < 0.03
    # What comes back is the best epoch's model, measured on the windows that `fit` checks on.
    rows = spread_out(check, SETTINGS["eval_windows_per_day"])
    kept = predict(model, Windows(check, 100, "cpu"), rows)
    loss = -np.log(kept[np.arange(len(kept)), check.y[rows]]).mean()
    assert loss == pytest.approx(min(h["log_loss"] for h in history), abs=1e-4)


def test_the_speed_test_runs_the_training_loop():
    assert time_epoch(SETTINGS | {"windows_per_day": 200}, products=2) > 0


def test_scores_by_hand():
    split = made_up(True, 0)
    rows = np.arange(100, 104)
    split.y[rows], split.later[rows] = [2, 0, 1, 2], np.array([[1.0], [-3.0], [9.0], [-2.0]])
    prob = np.array([[0.1, 0.1, 0.8], [0.7, 0.2, 0.1], [0.2, 0.6, 0.2], [0.1, 0.2, 0.7]])
    s = scores(split, rows, prob, [0, 1, 10]).row(0, named=True)
    assert s["accuracy"] == 1 and s["macro_f1"] == 1 and s["half_spread"] == 1 and s["calls"] == 0.75
    assert s["log_loss"] == pytest.approx(-np.log([0.8, 0.7, 0.6, 0.7]).mean())
    assert s["move0"] == pytest.approx((1 + 3 - 2) / 3)


def test_scores_without_any_call_join_the_others():
    split = made_up(True, 0)
    rows = split.ends[:50]
    flat = scores(split, rows, np.tile([0.2, 0.6, 0.2], (50, 1)), [0])
    other = scores(split, rows, np.tile([0.2, 0.2, 0.6], (50, 1)), [0])
    assert flat["move0"][0] is None and len(pl.concat([flat, other])) == 2


def test_logistic_baseline_finds_the_signal():
    train, test = made_up(True, 0), made_up(True, 1)
    scale = {"XX": np.ones(6)}
    x, z = (design(s, s.ends, scale, True) for s in (train, test))
    assert x.shape[1] == 10  # six inputs, and the size of the four that can be negative
    prob = probabilities(fit_logistic(x, train.y[train.ends]), z)
    assert (prob.argmax(1) == test.y[test.ends]).mean() > 0.9
