"""What is downloaded, where it goes and the limits; overridable by environment variables."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path

DATASET = "GLBX.MDP3"
KEY_VAR = "DATABENTO_API_KEY"
ENV_FILE = Path("~/.config/locutus/databento.env")

# Load order: daily bars first, because they supply the symbols of every finer bar.
BAR_SCHEMAS = ("ohlcv-1d", "ohlcv-1h", "ohlcv-1m", "ohlcv-1s")
# Equity indices, Treasuries, energy, metals, currencies, grains.
MBO_PRODUCTS = (
    "ES", "NQ", "RTY",
    "ZN", "ZF", "ZT", "ZB",
    "CL", "NG",
    "GC", "SI", "HG",
    "6E", "6J",
    "ZS",
)  # fmt: skip

GB = 1_000_000_000


@dataclass(frozen=True)
class Settings:
    root: Path  # folder of this dataset
    limit_bytes: int = 250 * GB
    warn_bytes: int = 200 * GB
    keep_free_bytes: int = 10 * GB  # never fill the disk beyond this
    workers: int = 6
    products: tuple[str, ...] = MBO_PRODUCTS


def read_env_file(path: Path) -> dict[str, str]:
    """KEY=value lines; refuses a file other users can read, since it holds the API key."""
    path = path.expanduser()
    if not path.exists():
        return {}
    if path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise PermissionError(f"{path} is readable by other users; run: chmod 600 {path}")
    out = {}
    for line in path.read_text().splitlines():
        line = line.strip().removeprefix("export ")
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            out[key.strip()] = value.strip().strip("'\"")
    return out


def variables(env_file: Path = ENV_FILE) -> dict[str, str]:
    """The env file overlaid with the process environment (which wins)."""
    return {**read_env_file(env_file), **os.environ}


def load_settings(env_file: Path = ENV_FILE) -> Settings:
    env = variables(env_file)
    base = Path(env.get("LOCUTUS_DATA_ROOT") or "~/market_data").expanduser()
    limit = int(float(env.get("LOCUTUS_DISK_LIMIT_GB") or 250) * GB)
    return Settings(
        root=base / "databento" / DATASET,
        limit_bytes=limit,
        warn_bytes=int(limit * 0.8),
        workers=int(env.get("LOCUTUS_WORKERS") or 6),
    )
