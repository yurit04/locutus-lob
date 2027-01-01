"""python -m deep_lob build | train | speed | score   (see README.md)"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import multiprocessing
import tomllib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import polars as pl
import torch
from assimilator import mbo_days

from ._baselines import design, fit_logistic, probabilities, scales
from ._clock import build_clock_day, on_clock
from ._config import DEFAULT, Config, load_config
from ._dataset import build_day, load_split, path, spread_out
from ._model import DeepLOB
from ._score import scores
from ._train import Windows, device, fit, predict, time_epoch


def products(cfg: Config) -> list[str]:
    return cfg.data["train_products"] + cfg.data["transfer_products"]


def build(cfg: Config, args) -> None:
    """Datasets for every configured day the store has. Existing files are kept."""
    make, target, names, days = build_day, cfg, products(cfg), set(cfg.sessions)
    if args.clock:
        make, target, names = build_clock_day, on_clock(cfg), cfg.data["train_products"]
        days -= set(cfg.days["normalize"])
    todo = [
        (p, d) for p in names for d in sorted(days & set(mbo_days(p))) if not path(target, p, d).exists()
    ]
    print(f"{len(todo)} product-days to build in {target.root}")
    with ProcessPoolExecutor(args.jobs) as pool:
        for line in pool.map(make, [cfg] * len(todo), *zip(*todo)) if todo else ():
            print(line, flush=True)


def run_dir(cfg: Config, label: str, k: int, seed: int, relative: bool, tag: str = "") -> Path:
    variant = ("_relative" if relative else "") + (f"_{tag}" if tag else "")
    return cfg.root / "runs" / cfg.name / f"{label}_{k}{variant}_seed{seed}"


def train(cfg: Config, args) -> None:
    folder = run_dir(cfg, args.label, args.horizon, args.seed, args.relative, args.tag)
    if (folder / "model.pt").exists():
        raise SystemExit(f"{folder} is already trained")
    changes = tomllib.loads("\n".join(args.set))
    # Precision is about speed and number range, not the study's design; history.json records it.
    if changes.keys() - {"half_precision"} and not args.tag:
        raise SystemExit("--set needs a --tag, so that the run is not taken for one with the fixed settings")
    settings = cfg.train | changes
    names = cfg.data["train_products"]
    fit_on, check_on = (
        load_split(cfg, names, cfg.days[d], args.label, args.horizon, cfg.days["train"], args.relative)
        for d in ("train", "validate")
    )
    # The paper stops on accuracy; the clean label is judged on log loss, so it stops on that.
    select = "accuracy" if args.label == "paper" else "log_loss"
    model, history = fit(fit_on, check_on, settings, args.seed, select, log=lambda s: print(s, flush=True))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "history.json").write_text(json.dumps({"settings": settings, "device": device(), "epochs": history}, indent=1))
    torch.save(model.state_dict(), folder / "model.pt")


def speed(cfg: Config, args) -> None:
    """How long a full epoch takes here, with one network or several at once. Needs no data."""
    names, days = len(cfg.data["train_products"]), len(cfg.days["train"])
    settings = cfg.train | tomllib.loads("\n".join(args.set))
    print(f"device {device()}, half precision {settings['half_precision']}")
    for jobs in args.jobs:
        # A GPU library cannot be used in a forked process, so start fresh ones.
        with ProcessPoolExecutor(jobs, multiprocessing.get_context("spawn")) as pool:
            took = max(pool.map(time_epoch, [settings] * jobs, [names] * jobs)) * days
        print(f"{jobs} at once: {took:.0f}s per epoch each, {took / jobs:.0f}s per epoch overall", flush=True)


def score(cfg: Config, args) -> None:
    """Every trained network and the baselines on `args.days`. The main test can be scored only once."""
    target = cfg.root / "scores" / cfg.name / f"{args.days}.parquet"
    if args.days == "main":
        if target.exists():
            raise SystemExit(f"the main test was already scored: {target}")
        missing = [d for d in cfg.days["main"] for p in products(cfg) if not path(cfg, p, d).exists()]
        if missing:
            raise SystemExit(f"the main test is not complete yet: no data for {sorted(set(missing))}")
    tables = []
    for label in ("paper", "clean"):
        for k in cfg.task["horizons"]:
            tables += score_task(cfg, args.days, label, k)
    target.parent.mkdir(parents=True, exist_ok=True)
    pl.concat(tables).write_parquet(target)
    print(target)


def score_task(cfg: Config, days: str, label: str, k: int) -> list[pl.DataFrame]:
    known, delays, fit_days = cfg.data["train_products"], cfg.task["delays_ms"], cfg.days["train"]
    folders = {
        (relative, seed): folder
        for relative in (False, True) for seed in cfg.train["seeds"]
        if (folder := run_dir(cfg, label, k, seed, relative)).joinpath("model.pt").exists()
    }  # fmt: skip
    if not folders:
        return []
    scale = {p: scales(cfg, p, fit_days, k) for p in products(cfg)}
    learn = load_split(cfg, known, fit_days, label, k, fit_days)
    learn_rows = spread_out(learn, cfg.train["windows_per_day"])
    test = load_split(cfg, products(cfg), cfg.days[days], label, k, fit_days)
    rows = spread_out(test, cfg.train["eval_windows_per_day"])

    tables = []

    def add(name: str, seed: int | None, prob: np.ndarray) -> None:
        tables.append(
            scores(test, rows, prob, delays).with_columns(
                model=pl.lit(name), seed=pl.lit(seed, pl.Int64), label=pl.lit(label), horizon=pl.lit(k),
                transfer=~pl.col("product").is_in(known),
            )
        )  # fmt: skip

    share = np.bincount(learn.y[learn_rows], minlength=3) / len(learn_rows)
    add("class shares", None, np.tile(share, (len(rows), 1)))
    for name, full in (("past move", False), ("logistic", True)):
        x, z = design(learn, learn_rows, scale, full), design(test, rows, scale, full)
        add(name, None, probabilities(fit_logistic(x, learn.y[learn_rows]), z))
        if full:  # stronger: one fit per product; for products the network has seen only
            prob = np.full((len(rows), 3), 1 / 3)
            learn_product = np.array([p for p, _ in learn.groups])[learn.group[learn_rows]]
            test_product = np.array([p for p, _ in test.groups])[test.group[rows]]
            for p in known:
                own, at = learn_product == p, test_product == p
                prob[at] = probabilities(fit_logistic(x[own], learn.y[learn_rows][own]), z[at])
            add("logistic, own product", None, prob)
            tables[-1] = tables[-1].filter(~pl.col("transfer"))
    dev = device()
    for (relative, seed), folder in folders.items():
        split = load_split(cfg, products(cfg), cfg.days[days], label, k, fit_days, True) if relative else test
        model = DeepLOB(cfg.data["depth"]).to(dev)
        model.load_state_dict(torch.load(folder / "model.pt", map_location=dev, weights_only=True))
        prob = predict(model, Windows(split, cfg.train["lookback"], dev), rows)
        add("DeepLOB, relative prices" if relative else "DeepLOB", seed, prob)
    return tables


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m deep_lob")
    parser.add_argument("--config", type=Path, default=DEFAULT)
    commands = parser.add_subparsers(required=True)
    p = commands.add_parser("build", help="replay sessions and store samples")
    p.add_argument("--jobs", type=int, default=2, help="an ES day needs 9 GB of memory")
    p.add_argument("--clock", action="store_true", help="targets over fixed times instead, for the regressions")
    p.set_defaults(run=build)
    p = commands.add_parser("train", help="train one network")
    p.add_argument("--label", choices=["paper", "clean"], required=True)
    p.add_argument("--horizon", type=int, required=True)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--relative", action="store_true", help="prices as ticks from the mid")
    p.add_argument("--set", nargs="*", default=[], metavar="KEY=VALUE", help="trial settings")
    p.add_argument("--tag", default="", help="name of a trial; `score` leaves trials out")
    p.set_defaults(run=train)
    p = commands.add_parser("speed", help="time the training loop on this machine, without data")
    p.add_argument("--jobs", type=int, nargs="+", default=[1], help="numbers of networks to train at once")
    p.add_argument("--set", nargs="*", default=[], metavar="KEY=VALUE", help="other settings")
    p.set_defaults(run=speed)
    p = commands.add_parser("score", help="score all trained networks and the baselines")
    p.add_argument("--days", choices=["validate", "preliminary", "main"], required=True)
    p.set_defaults(run=score)
    args = parser.parse_args()
    started = dt.datetime.now()
    args.run(load_config(args.config), args)
    print(f"done in {(dt.datetime.now() - started).total_seconds():.0f}s")


if __name__ == "__main__":
    main()
