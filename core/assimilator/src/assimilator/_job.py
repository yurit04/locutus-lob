"""The macOS LaunchAgent that keeps the store current."""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

LABEL = "com.locutus-lob.assimilate"
HOUR, MINUTE = 10, 10  # local time; a run missed while asleep starts on wake


def plist_path() -> Path:
    return Path(f"~/Library/LaunchAgents/{LABEL}.plist").expanduser()


def log_path() -> Path:
    return Path("~/Library/Logs/locutus/assimilate.log").expanduser()


def program() -> Path:
    return Path(sys.prefix) / "bin" / "assimilate"


def build_plist() -> bytes:
    """Runs at login and daily. Holds no credentials: the job reads the env file itself."""
    job = {
        "Label": LABEL,
        # caffeinate keeps the Mac from idle-sleeping in the middle of a download
        "ProgramArguments": ["/usr/bin/caffeinate", "-i", str(program()), "update", "--wait"],
        "RunAtLoad": True,
        "StartCalendarInterval": {"Hour": HOUR, "Minute": MINUTE},
        "StandardOutPath": str(log_path()),
        "StandardErrorPath": str(log_path()),
    }
    if extra := {k: v for k, v in os.environ.items() if k.startswith("LOCUTUS_")}:
        job["EnvironmentVariables"] = extra
    return plistlib.dumps(job)


def _launchctl(*args: str, check: bool = True) -> None:
    subprocess.run(["launchctl", *args], check=check, capture_output=not check)


def install() -> str:
    if sys.platform != "darwin":
        raise RuntimeError("install-job supports macOS only; elsewhere, schedule `assimilate update`")
    if not program().exists():
        raise RuntimeError(f"{program()} not found; run `uv sync --all-packages` first")
    protected = [Path.home() / d for d in ("Desktop", "Documents", "Downloads")]
    if any(program().is_relative_to(d) for d in protected):
        raise RuntimeError(
            f"{program()} is in a folder macOS hides from background jobs; "
            "move the repo out of Desktop, Documents and Downloads"
        )
    log_path().parent.mkdir(parents=True, exist_ok=True)
    path = plist_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}", check=False)  # replace an older one
    path.write_bytes(build_plist())
    _launchctl("bootstrap", f"gui/{os.getuid()}", str(path))
    return f"installed {path}: runs now, at login and daily at {HOUR}:{MINUTE:02}; log {log_path()}"


def uninstall() -> str:
    _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}", check=False)
    plist_path().unlink(missing_ok=True)
    return "job removed; the data is untouched"
