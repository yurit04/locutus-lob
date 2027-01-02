"""The strategies that history can test. Each is fitted on one period and judged on another."""

from __future__ import annotations

import numpy as np
import polars as pl
from scipy.optimize import minimize
from scipy.special import expit, logit

from ._score import API_FEE, fee

VOL_INPUTS = ("v5m", "v15m", "v1h", "v6h", "v1d", "v_slot")
DAY_NS = 86_400 * 1_000_000_000


class VarianceModel:
    """Strategy 3: log variance over the rest of the window from trailing variances and the clock."""

    def _inputs(self, table: pl.DataFrame) -> np.ndarray:
        logs = np.log(table.select(VOL_INPUTS).to_numpy() + 1e-9)
        angle = 2 * np.pi * (table["window"].to_numpy() % DAY_NS) / DAY_NS
        clock = [f(k * angle) for k in (1, 2) for f in (np.sin, np.cos)]
        return np.column_stack([np.ones(len(logs)), logs, *clock])

    def fit(self, table: pl.DataFrame) -> VarianceModel:
        x, y = self._inputs(table), np.log(table["v_next"].to_numpy() + 1e-9)
        ok = np.isfinite(x).all(1) & np.isfinite(y)
        self.weights, *_ = np.linalg.lstsq(x[ok], y[ok], rcond=None)
        # exp of a mean log is too low: scale so that the forecast is right on average
        self.scale = table["v_next"].to_numpy()[ok].mean() / np.exp(x[ok] @ self.weights).mean()
        return self

    def predict(self, table: pl.DataFrame) -> np.ndarray:
        return self.scale * np.exp(self._inputs(table) @ self.weights)


class Blend:
    """Logistic regression of the outcome on log odds: does a model know more than the quote?"""

    def fit(self, probs: list[np.ndarray], up: np.ndarray) -> Blend:
        x, y = self._inputs(probs), np.asarray(up, float)

        def loss(w):
            z = x @ w
            gradient = x.T @ (expit(z) - y) / len(y)
            return np.mean(np.logaddexp(0, z) - y * z), gradient

        self.weights = minimize(loss, np.zeros(x.shape[1]), jac=True, method="BFGS").x
        p = expit(x @ self.weights)
        # Sandwich errors are not needed: fit this on one quote per window.
        self.errors = np.sqrt(np.diag(np.linalg.inv((x * (p * (1 - p))[:, None]).T @ x)))
        return self

    @staticmethod
    def _inputs(probs: list[np.ndarray]) -> np.ndarray:
        return np.column_stack(
            [np.ones(len(probs[0])), *(logit(np.clip(p, 0.005, 0.995)) for p in probs)]
        )

    def predict(self, probs: list[np.ndarray]) -> np.ndarray:
        return expit(self._inputs(probs) @ self.weights)


def same_close(short: pl.DataFrame, long: pl.DataFrame, rate: float = API_FEE) -> pl.DataFrame:
    """Strategy 2: pairs of windows with one close, quoted at the same minute.

    The contract with the lower strike pays whenever the other does, so buying it at the ask and selling
    the other at the bid cannot lose more than the price paid. `lock` is the profit that is certain.
    """
    cols = ["close", "ts_known", "strike", "bid", "ask", "up"]
    both = short.select("window", "minute", *cols).join(
        long.select(cols), on=["close", "ts_known"], suffix="_long"
    )
    low_is_long = pl.col("strike_long") <= pl.col("strike")
    pick = lambda a, b: pl.when(low_is_long).then(pl.col(a)).otherwise(pl.col(b))  # noqa: E731
    both = both.with_columns(
        buy=pick("ask_long", "ask"), sell=pick("bid", "bid_long"),
        up_low=pick("up_long", "up"), up_high=pick("up", "up_long"),
    )  # fmt: skip
    cost = fee(pl.col("buy"), rate) + fee(pl.col("sell"), rate)
    return both.with_columns(lock=pl.col("sell") - pl.col("buy") - cost).with_columns(
        profit=pl.col("lock")
        + pl.col("up_low").cast(pl.Float64)
        - pl.col("up_high").cast(pl.Float64)
    )
