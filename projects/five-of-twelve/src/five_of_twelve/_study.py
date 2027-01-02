"""The history study of strategies 1 to 3. Rules fixed before the first run:

- fit on windows before 1 December 2026, judge on December, leave January 2027 alone;
- the index is read 5 s before a quote's `ts_known`, and trades are at that quote, one contract;
- a strategy passes if the 95% interval of profit per contract is above zero at the API fee, and the
  profit is still positive at the app fee.

Changed after the first run: quotes without both a buyer and a seller, and quotes at the close, are
left out. The first run took them for real offers, and one variant passed only by "buying" winners at
99 cents after the outcome was known.

A taker buys at a quote seen seconds earlier, which flatters it. Failing here is therefore strong
evidence; passing is only a reason to test on live books.
"""

from __future__ import annotations

import datetime as dt

import numpy as np
import polars as pl

from ._fair import prob_up
from ._history import build
from ._score import API_FEE, APP_FEE, log_loss, summary, taker
from ._signals import Blend, VarianceModel, same_close

FIRST, SPLIT, END = dt.date(2026, 10, 28), dt.date(2026, 12, 1), dt.date(2027, 1, 1)
EDGES = (0.0, 0.01, 0.02, 0.04)
DAY_NS = 86_400 * 1_000_000_000


def split_ns() -> int:
    return (SPLIT - dt.date(1970, 1, 1)).days * DAY_NS


def score(name: str, prob, table: pl.DataFrame) -> list[dict]:
    """Every edge and both fees, all minutes together."""
    bid, ask, up, window = (table[c].to_numpy() for c in ("bid", "ask", "up", "window"))
    rows = []
    for edge in EDGES:
        api = taker(prob, bid, ask, up, window, edge=edge, rate=API_FEE)
        app = taker(prob, bid, ask, up, window, edge=edge, rate=APP_FEE)
        rows.append({"strategy": name, "edge": edge, **api._asdict(), "mean_app_fee": app.mean,
                     "passes": bool(api.low > 0 and app.mean > 0)})  # fmt: skip
    return rows


def run(asset: str = "btc", *, delay: int = 5, settings=None) -> dict[str, pl.DataFrame]:
    """`information` (log loss by minute), `blend` (weights), `trades` (profit), `locks` (pairs)."""
    table, paths = build(asset, "5m", FIRST, END, delay=delay, settings=settings)
    fit = (table["window"] < split_ns()).to_numpy()
    strike, left, up = (table[c].to_numpy() for c in ("strike", "left", "up"))
    mid = ((table["bid"] + table["ask"]) / 2).to_numpy()
    minute = table["minute"].to_numpy()

    forecast = VarianceModel().fit(table.filter(fit)).predict(table)
    # Scale of the plain model's variance, so that it is not judged on a wrong constant.
    plain = table["v1h"].to_numpy()
    plain = plain * table["v_next"].to_numpy()[fit].mean() / plain[fit].mean()
    probs = {
        "fair value, last hour's volatility": prob_up(paths, strike, left, plain),
        "fair value, forecast volatility": prob_up(paths, strike, left, forecast),
    }
    lead = probs["fair value, forecast volatility"]

    blended, weights = np.full(len(table), np.nan), []
    for m in range(1, 5):
        here = minute == m
        blend = Blend().fit([mid[here & fit], lead[here & fit]], up[here & fit])
        blended[here] = blend.predict([mid[here], lead[here]])
        weights.append({"minute": m, "quote": blend.weights[1], "quote_se": blend.errors[1],
                        "model": blend.weights[2], "model_se": blend.errors[2]})  # fmt: skip
    probs["quote corrected by the model"] = blended

    test = ~fit
    information = []
    for m in range(1, 5):
        here = test & (minute == m)
        information.append({
            "minute": m, "windows": int(here.sum()),
            "spread": float((table["ask"] - table["bid"]).to_numpy()[here].mean()),
            "quote": log_loss(mid[here], up[here]).mean(),
            **{k: log_loss(p[here], up[here]).mean() for k, p in probs.items()},
        })  # fmt: skip

    trades = []
    for name, prob in probs.items():
        trades += score(name, prob[test], table.filter(test))
    # Strategy 1: only the first minute, where the head start over the strike matters most.
    first = test & (minute == 1)
    trades += score("first minute only", lead[first], table.filter(first))

    locks = []
    for horizon in ("15m", "1h"):
        long, _ = build(asset, horizon, FIRST, END, delay=delay, settings=settings)
        pairs = same_close(table, long).filter(pl.col("window") >= split_ns())
        taken = pairs.filter(pl.col("lock") > 0)
        got = summary(taken["profit"].to_numpy(), taken["close"].to_numpy())
        locks.append({"pair": f"5m with {horizon}", "quotes": pairs.height, "certain": taken.height,
                      "mean_lock": taken["lock"].mean(), **got._asdict()})  # fmt: skip
    return {
        "information": pl.DataFrame(information),
        "blend": pl.DataFrame(weights),
        "trades": pl.DataFrame(trades),
        "locks": pl.DataFrame(locks),
    }
