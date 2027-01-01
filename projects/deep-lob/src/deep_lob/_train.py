"""Fitting the network and predicting with it."""

from __future__ import annotations

import datetime as dt
import time

import numpy as np
import torch
from torch import nn

from ._dataset import FEATURES, Split, drawn, spread_out
from ._model import DeepLOB


def device() -> str:
    if torch.cuda.is_available():
        return "cuda"
    return "mps" if torch.backends.mps.is_available() else "cpu"


class Windows:
    """The rows of a split on the device, cut into windows on demand."""

    def __init__(self, split: Split, lookback: int, dev: str):
        self.x, self.dev = torch.from_numpy(split.x).to(dev), dev
        self.y = torch.from_numpy(split.y.astype(np.int64)).to(dev)
        self.back = torch.arange(1 - lookback, 1, device=dev)

    def __call__(self, ends: torch.Tensor) -> torch.Tensor:
        return self.x[ends[:, None] + self.back]


@torch.no_grad()
def predict(model: DeepLOB, windows: Windows, ends: np.ndarray, batch: int = 2048) -> np.ndarray:
    """Class probabilities for the windows ending at `ends`."""
    model.eval()
    rows = torch.from_numpy(ends).to(windows.dev)
    return torch.cat([model(windows(b)).softmax(1) for b in rows.split(batch)]).cpu().numpy()


def fit(
    train: Split, validate: Split, settings: dict, seed: int, select: str, dev: str | None = None, log=print
) -> tuple[DeepLOB, list[dict]]:
    """Train until `select` ("accuracy" or "log_loss") on the validation days stops improving.

    Returns the best epoch's model and one record per epoch.
    """
    dev = dev or device()
    half = settings["half_precision"] and dev != "cpu"
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    model = DeepLOB(train.x.shape[1] // 4).to(dev)
    optimizer = torch.optim.Adam(
        model.parameters(), lr=settings["learning_rate"], eps=settings["adam_epsilon"]
    )
    fit_on, check_on = (Windows(s, settings["lookback"], dev) for s in (train, validate))
    check = spread_out(validate, settings["eval_windows_per_day"])
    truth = validate.y[check]
    best, kept, history = np.inf, None, []
    for epoch in range(settings["max_epochs"]):
        began = time.time()
        model.train()
        total = torch.zeros((), device=dev)
        rows = torch.from_numpy(drawn(train, settings["windows_per_day"], rng)).to(dev)
        for step, b in enumerate(rows.split(settings["batch"]), 1):
            with torch.autocast(dev, torch.float16, enabled=half):
                raw = model(fit_on(b))
            loss = nn.functional.cross_entropy(raw.float(), fit_on.y[b])
            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            optimizer.step()
            total += loss.detach() * len(b)
            if dev == "mps" and step % 100 == 0:
                # Steps are queued faster than the GPU runs them; over an epoch the queue fills its memory.
                torch.mps.synchronize()
        train_loss = total.item() / len(rows)  # waits for the GPU, so the timing below is right
        trained = time.time() - began
        p = predict(model, check_on, check)
        record = {
            "epoch": epoch, "train_loss": train_loss,
            "log_loss": float(-np.log(np.maximum(p[np.arange(len(p)), truth], 1e-12)).mean()),
            "accuracy": float((p.argmax(1) == truth).mean()),
            "train_seconds": trained, "check_seconds": time.time() - began - trained,
        }  # fmt: skip
        history.append(record)
        log(" ".join(f"{k} {v:.4g}" for k, v in record.items()))
        cost = record["log_loss"] if select == "log_loss" else -record["accuracy"]
        if not np.isfinite(record["log_loss"]):
            raise FloatingPointError(f"training diverged in epoch {epoch}")
        if cost < best:
            best, best_epoch = cost, epoch
            kept = {k: v.detach().clone() for k, v in model.state_dict().items()}
        elif epoch - best_epoch >= settings["patience"]:
            break
    model.load_state_dict(kept)
    return model, history


def time_epoch(settings: dict, products: int) -> float:
    """Seconds for one day of every product in the training loop, on random data of the real shape."""
    rows, rng = settings["windows_per_day"] + settings["lookback"], np.random.default_rng(0)
    n = rows * products
    x, y = rng.normal(size=(n, 40)).astype(np.float32), rng.integers(0, 3, n)
    group, none = np.repeat(np.arange(products), rows), np.zeros((n, len(FEATURES)), np.float32)
    ends = np.flatnonzero(np.arange(n) % rows >= settings["lookback"] - 1)
    split = Split(x, y, none[:, 0], none, none[:, :1], group, ends, [(str(p), dt.date.min) for p in range(products)])
    _, history = fit(split, split, settings | {"max_epochs": 3}, 0, "log_loss", log=lambda s: None)
    return history[1]["train_seconds"]  # the first epoch warms up; in the last, other processes may have ended
