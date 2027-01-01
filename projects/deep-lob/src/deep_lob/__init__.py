"""DeepLOB on CME futures: datasets, labels, the network, baselines and scoring."""

from ._baselines import design, fit_logistic, probabilities, scales
from ._clock import CLOCK_SECONDS, build_clock_day, clock_moves, on_clock
from ._config import Config, load_config
from ._dataset import (
    FEATURES,
    Split,
    build_day,
    drawn,
    features,
    flatten,
    load_split,
    normalizer,
    pooled,
    sampled_rows,
    spread_out,
    usable,
)
from ._labels import DOWN, FLAT, UP, classes, flat_threshold, later_moves, smoothed_moves
from ._model import DeepLOB
from ._score import scores
from ._train import Windows, fit, predict

__all__ = [
    "CLOCK_SECONDS", "DOWN", "FEATURES", "FLAT", "UP",
    "Config", "DeepLOB", "Split", "Windows",
    "build_clock_day", "build_day", "classes", "clock_moves", "design", "drawn", "features", "fit", "fit_logistic", "flat_threshold", "flatten",
    "later_moves", "load_config", "load_split", "normalizer", "on_clock", "pooled", "predict", "probabilities",
    "sampled_rows", "scales", "scores", "smoothed_moves", "spread_out", "usable",
]  # fmt: skip
