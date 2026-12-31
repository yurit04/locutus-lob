---
name: new-core-module
description: Scaffold a new core package under core/ (e.g. book replay, order-flow features, queue simulation, execution) and wire it into the dependency DAG. Use when the user wants a new reusable building block.
---

# New core module

1. **Agree on the plan first** (name, purpose, public API, which core packages it depends on).
   Names follow the Borg theme; see the root `CLAUDE.md` graph for the packages that exist. The name
   must not match, or nearly match, a package, project or command in
   https://github.com/yurit04/collective-alpha.
2. Check the graph: `uv run python tools/check_architecture.py --graph`. The new package may
   depend only on existing core packages, and nothing may end up depending on it in a cycle.
3. Create `core/<name>/`:
   ```
   pyproject.toml   README.md   CLAUDE.md
   src/<import_name>/__init__.py      # public API only; internals in _private modules
   tests/__init__.py  tests/test_*.py
   ```
   `pyproject.toml` template:
   ```toml
   [project]
   name = "<name>"
   version = "0.1.0"
   description = "..."
   readme = "README.md"
   requires-python = ">=3.12"
   dependencies = ["polars>=1.20"]   # core deps + third-party it imports

   # one entry per core dependency:
   # [tool.uv.sources]
   # other-core = { workspace = true }

   [build-system]
   requires = ["hatchling"]
   build-backend = "hatchling.build"

   [tool.hatch.build.targets.wheel]
   packages = ["src/<import_name>"]
   ```
4. Import dependencies only through their public API (top-level names). Read each dependency's
   `CLAUDE.md` for that API instead of its internals.
5. `uv sync --all-packages`, then `uv run pytest` and `uv run python tools/check_architecture.py`.
6. Add the package to the "Current core graph" table in the root `CLAUDE.md` and to the root
   `README.md`. Write a short `docs/decisions/NNNN-<name>.md` if there were notable design choices.
7. Add a demo notebook folder `projects/<demo>/notebooks/<name>/` (at least `00_*.ipynb`)
   showing the module, using only the module and its declared dependencies; declare the module
   in the demo project's `pyproject.toml`; execute the notebook and commit it with outputs.
   The first core package creates the demo project (see the `new-project` skill) and records its
   name in the root `CLAUDE.md`.
8. If the module keeps a store (its own data root), default it under `~/market_data/`, make it
   overridable by an environment variable, and say so in its `CLAUDE.md`.
