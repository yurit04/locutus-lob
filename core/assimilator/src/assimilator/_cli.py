"""`assimilate`: the command line of the store."""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import sys
import time
from dataclasses import replace

import polars as pl

from . import _job
from ._config import BAR_SCHEMAS, ENV_FILE, KEY_VAR, load_settings, read_env_file
from ._load import KINDS, Report, backfill, estimate, update
from ._read import coverage, status
from ._store import BusyError

log = logging.getLogger("assimilator")


def _print_status() -> None:
    for key, value in status().items():
        if value not in (None, ""):
            print(f"{key:16} {value:.1f}" if isinstance(value, float) else f"{key:16} {value}")
    with pl.Config(tbl_rows=-1, tbl_hide_dataframe_shape=True, tbl_hide_column_data_types=True):
        print(coverage())


def _print_estimate() -> None:
    table = estimate()
    with pl.Config(tbl_rows=-1, tbl_hide_dataframe_shape=True, tbl_hide_column_data_types=True,
                   float_precision=1):  # fmt: skip
        print(table)
    total = table["expected_disk_gb"].sum()
    s = status()
    print(f"expected on disk: {total:.0f} GB; limit {s['limit_gb']:.0f} GB, "
          f"free disk {s['disk_free_gb']:.0f} GB")  # fmt: skip


def _update(wait: bool) -> Report:
    """`--wait`: at login the network may not be up yet, so try for about half an hour."""
    for attempt in range(1, 7):
        try:
            return update()
        except (OSError, BusyError) as exc:  # requests' errors are OSErrors
            if not wait or attempt == 6 or isinstance(exc, PermissionError):
                raise
            log.warning("%s; trying again in 5 minutes", type(exc).__name__)
            time.sleep(300)
    raise AssertionError("unreachable")


def _install() -> str:
    if KEY_VAR not in read_env_file(ENV_FILE):
        raise RuntimeError(
            f"background jobs do not see your shell's variables: put {KEY_VAR}=... "
            f"in {ENV_FILE} (chmod 600)"
        )
    return _job.install()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="assimilate", description="Databento CME futures store")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("estimate", help="size of the full scope; downloads no market data")
    b = sub.add_parser("backfill", help="download history; safe to interrupt and repeat")
    b.add_argument("kinds", nargs="*", metavar="kind", help=f"{', '.join(KINDS)} (default: all)")
    b.add_argument("--schemas", nargs="+", choices=BAR_SCHEMAS, default=BAR_SCHEMAS)
    b.add_argument("--since", type=dt.date.fromisoformat, help="first day to download")
    b.add_argument("--products", nargs="+", help="MBO and definitions only of these")
    u = sub.add_parser("update", help="append the days since the last run")
    u.add_argument("--wait", action="store_true", help="retry for a while if offline or busy")
    sub.add_parser("status", help="what is stored and how much space is left")
    sub.add_parser("install-job", help="macOS: update at login and daily")
    sub.add_parser("uninstall-job", help="macOS: remove the job, keep the data")
    args = parser.parse_args(argv)

    logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.WARNING)
    log.setLevel(logging.INFO)
    try:
        match args.command:
            case "estimate":
                _print_estimate()
            case "status":
                _print_status()
            case "install-job":
                print(_install())
            case "uninstall-job":
                print(_job.uninstall())
            case _:
                if args.command == "update":
                    report = _update(args.wait)
                else:
                    settings = load_settings()
                    if args.products:
                        settings = replace(settings, products=tuple(args.products))
                    report = backfill(
                        args.kinds or KINDS,
                        schemas=args.schemas,
                        since=args.since,
                        settings=settings,
                    )
                log.info("%s", report)
                if warning := status(settings=load_settings())["warning"]:
                    log.warning("%s", warning)
                return 0 if report.ok else 1
    except KeyboardInterrupt:
        print("interrupted; run the same command again to continue", file=sys.stderr)
        return 130
    except (RuntimeError, ValueError, OSError) as exc:
        log.error("%s", exc)
        return 1
    return 0
