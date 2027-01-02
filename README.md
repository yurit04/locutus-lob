<p align="center"><img src="docs/assets/logo.webp" alt="locutus-lob logo" width="300"></p>

# locutus-lob

[![ci](https://github.com/yurit04/locutus-lob/actions/workflows/ci.yml/badge.svg)](https://github.com/yurit04/locutus-lob/actions/workflows/ci.yml)

High-frequency trading research with limit order book replay, order-flow signals, and queue-aware execution simulation. Resistance to adverse selection is futile.

A self-contained platform for research at the tick and queue level. It brings in its own
market data, rebuilds the order book event by event, and studies what happens inside the
spread: which signals the order flow carries, where an order would sit in the queue, and what
it would actually be filled at.

## What it covers

The plan, from the data up (so far: market data for CME futures in `assimilator`, for crypto and
prediction markets in `interplex`, and book replay in `regenerator`):

1. **Market data.** Order book messages, trades and quotes from tick-level data sources, stored
   locally in a compact columnar format and read through one API.
2. **Book replay.** The limit order book rebuilt from those messages, to any depth and at any
   moment, with exchange and receive timestamps kept apart.
3. **Order-flow signals.** Features of the book and the trade flow (imbalance, queue sizes,
   trade signs, cancellations, price impact) computed point in time.
4. **Execution simulation.** Our own orders placed into the replayed book: queue position,
   latency, partial fills, fees and adverse selection.
5. **Strategy research.** Market-making and short-horizon strategies built on the pieces above
   and evaluated in that simulator.

## Principles

- **Point in time.** An event may use only what was known at its timestamp; every study says
  which clock it uses (exchange or receive) and models latency explicitly.
- **One time format.** Integer nanoseconds since the epoch, UTC, in storage and in every API.
- **Fast where it matters.** Book updates and queue simulation run in numpy, numba or polars,
  each checked against a slow, obviously correct reference implementation.
- **Data stays out of git.** Tick data lives under `~/market_data/`; the repo holds code,
  configs and notebooks.

## How it fits together

One [uv](https://docs.astral.sh/uv/) workspace. Reusable **core** packages (`core/`) form a
dependency DAG; **projects** (`projects/`) are studies and strategies that use core packages
and never each other. `tools/check_architecture.py` enforces these rules in tests, pre-commit,
CI and a Claude Code hook; [`CLAUDE.md`](CLAUDE.md) has the details and the rules for agents
working in the repo.

```
core/              reusable packages: data, book replay, signals, simulation, ...
projects/          research and strategies
tools/             the dependency-rule checker
tests/             repo-level tests
docs/decisions/    short design records
.claude/skills/    scaffolding for new core packages and projects
```

| Package | What it does |
|---|---|
| [`core/assimilator`](core/assimilator/README.md) | Databento CME futures data: download, local store, readers, daily update job |
| [`core/regenerator`](core/regenerator/README.md) | Order book replay from those messages: the touch, or any number of price levels |
| [`core/interplex`](core/interplex/README.md) | Crypto up/down contracts (Polymarket US, Kalshi) and the exchange books behind them: history, recorder, readers |
| [`projects/astrometrics`](projects/astrometrics/README.md) | Exploratory analysis and the demo notebooks |
| [`projects/deep-lob`](projects/deep-lob/README.md) | Replication of DeepLOB, a neural network on the order book |
| [`projects/five-of-twelve`](projects/five-of-twelve/README.md) | Can free crypto data beat the 5-minute up/down contracts after fees? |

Start with the notebook
[`00_data_access_and_eda.ipynb`](projects/astrometrics/notebooks/assimilator/00_data_access_and_eda.ipynb).

## Setup

Needs [uv](https://docs.astral.sh/uv/getting-started/installation/) (macOS, Linux, WSL2). It
installs Python 3.13 itself.

```bash
uv sync --all-packages          # .venv with the workspace, dev tools and the research stack
uv run pre-commit install       # lint and dependency rules on every commit
uv run jupyter lab
```

The research stack (root `pyproject.toml`, group `research`): JupyterLab, numpy, pandas,
polars, pyarrow, duckdb, scipy, statsmodels, scikit-learn, numba, matplotlib, seaborn,
plotly, tqdm.

## Checks

```bash
uv run ruff check .
uv run python tools/check_architecture.py
uv run pytest
```

CI runs the same on every push to `main` and every pull request (Python 3.12 and 3.13).
