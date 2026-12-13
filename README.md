<p align="center"><img src="docs/assets/logo.webp" alt="locutus-lob logo" width="300"></p>

# locutus-lob

[![ci](https://github.com/yurit04/locutus-lob/actions/workflows/ci.yml/badge.svg)](https://github.com/yurit04/locutus-lob/actions/workflows/ci.yml)

High-frequency trading research with limit order book replay, order-flow signals, and queue-aware execution simulation. Resistance to adverse selection is futile.

## How it fits together

One [uv](https://docs.astral.sh/uv/) workspace, the same shape as
[collective-alpha](https://github.com/yurit04/collective-alpha). Reusable **core** packages
(`core/`) form a dependency DAG; **projects** (`projects/`) use core packages and never each
other. `tools/check_architecture.py` enforces the rules; see [`CLAUDE.md`](CLAUDE.md).

No packages yet.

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
