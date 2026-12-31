"""The study's settings, read from a TOML file."""

from __future__ import annotations

import datetime as dt
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT = Path(__file__).resolve().parents[2] / "configs" / "deeplob.toml"


@dataclass(frozen=True)
class Config:
    name: str
    data: dict
    days: dict[str, list[dt.date]]
    task: dict
    train: dict
    root: Path

    @property
    def sessions(self) -> list[dt.date]:
        """All days in order; the previous sessions of a day are the ones before it here."""
        return sorted(d for days in self.days.values() for d in days)


def load_config(path: Path = DEFAULT, root: Path | None = None) -> Config:
    """`root` holds datasets and models; default `$LOCUTUS_DATA_ROOT/hive-mind` (`~/market_data`)."""
    base = Path(os.environ.get("LOCUTUS_DATA_ROOT", "~/market_data")).expanduser()
    return Config(path.stem, **tomllib.loads(path.read_text()), root=root or base / "hive-mind")
