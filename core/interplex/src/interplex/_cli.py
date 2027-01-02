"""`interplex`: the command line of the store."""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import sys

import httpx
import polars as pl

from . import _job
from ._config import ASSETS, HORIZONS, load_settings
from ._history import backfill
from ._read import status
from ._record import record

log = logging.getLogger("interplex")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="interplex", description="Crypto up/down contract data")
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("backfill", help="download history; safe to interrupt and repeat")
    b.add_argument("kind", choices=("index", "quotes", "kalshi"))
    b.add_argument("--since", type=dt.date.fromisoformat, required=True, help="first UTC day")
    b.add_argument(
        "--until", type=dt.date.fromisoformat, help="day after the last (default: today)"
    )
    b.add_argument("--asset", choices=ASSETS, default="btc")
    b.add_argument("--horizon", choices=HORIZONS, default="5m", help="quotes only")
    r = sub.add_parser("record", help="record the live feeds until interrupted")
    r.add_argument("--minutes", type=float, help="stop after this long")
    sub.add_parser("status", help="what is stored")
    sub.add_parser("install-job", help="macOS: keep recording in the background, from login on")
    sub.add_parser("uninstall-job", help="macOS: remove that job, keep the data")
    args = parser.parse_args(argv)

    logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.WARNING)
    log.setLevel(logging.INFO)
    settings = load_settings()
    try:
        match args.command:
            case "backfill":
                backfill(args.kind, args.since, args.until, asset=args.asset,
                         horizon=args.horizon, settings=settings)  # fmt: skip
            case "record":
                record(settings, args.minutes * 60 if args.minutes else None)
            case "install-job":
                print(_job.install())
            case "uninstall-job":
                print(_job.uninstall())
            case "status":
                with pl.Config(tbl_rows=-1, tbl_hide_dataframe_shape=True,
                               tbl_hide_column_data_types=True, float_precision=3):  # fmt: skip
                    print(status(settings=settings))
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except (RuntimeError, ValueError, OSError, httpx.HTTPError) as exc:
        log.error("%s", exc)
        return 1
    return 0
