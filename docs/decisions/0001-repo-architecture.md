# 0001: Repo architecture

Date: 2026-12-13. Status: accepted.

- One uv workspace (`core/*`, `projects/*`), one lockfile, one virtual env. Simple to work in.
  Trade-off: all projects share third-party versions; a project with conflicting needs can
  leave the workspace and use path dependencies on core.
- A shared env means anything is importable, so the rules (core DAG, independent projects,
  declared and public-only imports, demo notebooks per core package) are enforced by
  `tools/check_architecture.py`. It runs in pytest, pre-commit, CI and a Claude Code
  PostToolUse hook.
- The root carries a `research` dependency group (notebooks and the usual data science stack),
  installed by default, so a fresh `uv sync` gives a working research env before any package
  exists. Packages still declare what they import, so they keep working outside this env.
- Self-contained: locutus-lob brings in its own tick-level data (order book messages, trades,
  quotes) through its own core packages and depends on no other repo.
