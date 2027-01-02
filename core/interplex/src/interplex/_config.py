"""Where data goes, its limits, and the Polymarket US key."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path

ASSETS = ("btc", "eth", "sol", "xrp")  # those whose settlement index has public history
HORIZONS = {"5m": 300, "15m": 900, "1h": 3600}  # seconds
SLUG_PREFIX = {"btc": "cpc-btc", "eth": "cpceth-eth", "sol": "cpcsol-sol", "xrp": "cpcxrp-xrp"}

ENV_FILE = Path("~/.config/locutus/polymarket.env")
KEY_ID, SECRET_KEY = "POLYMARKET_KEY_ID", "POLYMARKET_SECRET_KEY"

GB = 1_000_000_000
NS = 1_000_000_000


@dataclass(frozen=True)
class Settings:
    root: Path
    limit_bytes: int = 100 * GB  # recording pauses above this; nothing is ever deleted
    keep_free_bytes: int = 20 * GB


def load_settings() -> Settings:
    base = Path(os.environ.get("LOCUTUS_DATA_ROOT") or "~/market_data").expanduser()
    limit = float(os.environ.get("LOCUTUS_INTERPLEX_LIMIT_GB") or 100)
    return Settings(root=base / "interplex", limit_bytes=int(limit * GB))


def polymarket_key(env_file: Path = ENV_FILE) -> tuple[str, str] | None:
    """(key id, secret), or None if not set. Refuses a file that other users can read."""
    path, values = env_file.expanduser(), {}
    if path.exists():
        if path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise PermissionError(f"{path} is readable by other users; run: chmod 600 {path}")
        for line in path.read_text().splitlines():
            name, eq, value = line.strip().removeprefix("export ").partition("=")
            if eq and not name.startswith("#"):
                values[name.strip()] = value.strip().strip("'\"")
    key, secret = (os.environ.get(n) or values.get(n) for n in (KEY_ID, SECRET_KEY))
    return (key, secret) if key and secret else None
