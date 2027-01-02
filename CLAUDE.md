# locutus-lob

High-frequency trading research (Borg-themed): limit order book replay, order-flow signals and
queue-aware execution simulation. One uv workspace: reusable **core** packages plus independent
**projects**. Self-contained: it has its own data layer for tick-level sources and depends
on no other repo.

## Layout

```
core/<package>/        reusable building blocks (src layout, own tests, own CLAUDE.md)
projects/<project>/    research / strategies; consume core packages only
projects/<demo>/notebooks/<core-package>/   demo notebooks, one folder per core package (rule 6)
tools/check_architecture.py   enforces the dependency rules below
tests/                 repo-level tests (architecture rules)
.github/workflows/ci.yml      lint, dependency rules and offline tests on push and pull request (3.12, 3.13)
docs/decisions/        short design records: why X over Y
.claude/skills/        new-core-module, new-project
```

The demo project (rule 6) is `projects/astrometrics`: it holds the demo notebooks of every core
package and exploratory analysis of the data.

## Dependency rules (enforced)

1. Core packages may depend on other core packages; the graph must stay acyclic.
2. Projects depend on core packages only.
3. A project never depends on another project.
4. Core never depends on a project.
5. Import another workspace package only if your `pyproject.toml` declares it, and only
   its public API (names exported from its top-level `__init__`). Modules starting with
   `_` are private.
6. Demo notebooks live in a project's `notebooks/<core-package>/` folder, one folder per core
   package. A notebook there shows that package and may use only it, the packages it declares
   as dependencies, and the project's own helpers. Any subfolder of a project's `notebooks/`
   must be named after a core package; research notebooks sit directly in `notebooks/`.
   Outputs are committed (the notebooks are read on GitHub); never strip them.

`python tools/check_architecture.py` checks all of this, notebooks included (also run by pytest,
pre-commit, CI and a Claude Code hook after every edit). `--graph` prints the current graph.

Current core graph:

| Package | Purpose | Depends on |
|---|---|---|
| `assimilator` | Databento CME data: download, local store, readers, daily update job | (nothing in repo) |
| `regenerator` | Order book replay from MBO messages: the touch, or any number of price levels | (nothing in repo) |
| `interplex` | Crypto up/down contracts (Polymarket US, Kalshi): settlement index, quotes, live exchange books and trades | (nothing in repo) |

## Environment

- uv manages everything: Python (`.python-version`, 3.13), the lockfile (`uv.lock`) and one
  virtual env (`.venv`) for the whole workspace. Never `pip install` into it; add a dependency
  with `uv add` (to the package that imports it) and commit `uv.lock`.
- The root `pyproject.toml` has two dependency groups, both installed by default:
  `dev` (pytest, ruff, pre-commit) and `research` (JupyterLab, numpy, pandas, polars, pyarrow,
  duckdb, scipy, statsmodels, scikit-learn, numba, matplotlib, seaborn, plotly, tqdm).
  The research group is for notebooks and exploration; a core package or project still declares
  every third-party package it imports in its own `pyproject.toml`.

## Commands

```bash
uv sync --all-packages                 # install every workspace package plus the dev and research groups
uv run pytest                          # offline tests (live API tests: uv run pytest -m live)
uv run ruff check .                    # lint
uv run python tools/check_architecture.py          # dependency rules (--graph prints the graph)
uv run jupyter lab                     # notebooks on the workspace env
uv run pre-commit install              # ruff + dependency rules on every commit
```

## Market data

- Tick data (order book messages, trades, quotes) is large: it never lives in the repo. Default
  root `~/market_data/` (git-ignored inside the repo too: `market_data/`, `/data/`, `outputs/`).
- Read data through the core package that owns it, never by globbing files in project code.
  `assimilator` owns the Databento CME futures data (bars, contract definitions, MBO) under
  `~/market_data/databento/`; its `CLAUDE.md` has the API and the traps.
  `interplex` owns the crypto and prediction market data under `~/market_data/interplex/`.
- Replays and simulations must be point in time: an event may use only what was known at its
  exchange or receive timestamp. Say which clock a study uses, and model latency explicitly.

## Safety rules for agents

- Credentials live in environment variables or `*.env` files outside git. Never print, log or
  commit them, and never put them in a config file that is committed.
- Do not delete anything under the data root without asking.
- Ask before starting long or large jobs: bulk tick or order book downloads, multi-day replays
  over a whole universe, or anything expected to take more than a few minutes or tens of GB.
- No live orders. Anything that could send an order to a broker or exchange needs the user's
  explicit go-ahead each time; never enable live trading unless the user asks in so many words.

## Conventions

- Python 3.12+, src layout, hatchling build, ruff (line length 100).
- A project that replicates a paper is named after the paper: DeepLOB is `projects/deep-lob`, imported as
  `deep_lob`. Other projects and all core packages follow the Borg theme.
- Names of core packages, projects and commands must not match, or nearly match, any in the
  owner's other repo, https://github.com/yurit04/collective-alpha (`core/`, `projects/` and the
  commands in its `CLAUDE.md`). Check there before naming anything new.
- Tests must run offline; mark real-API tests `@pytest.mark.live`.
- Every core package has a `CLAUDE.md` describing its public API, so other packages
  never need to read its internals.
- Hot loops (book updates, queue simulation) go in numpy / numba / polars, not per-event Python,
  and get a test against a slow, obviously correct reference implementation.
- Timestamps are integer nanoseconds since the epoch, UTC, in storage and APIs; convert to
  exchange-local time only for display.
- Record notable design choices in `docs/decisions/NNNN-title.md`.
