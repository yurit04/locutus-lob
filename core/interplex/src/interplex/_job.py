"""The macOS LaunchAgent that keeps the recorder running, from a copy outside the repo."""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

LABEL = "com.locutus-lob.interplex"


def plist_path() -> Path:
    return Path(f"~/Library/LaunchAgents/{LABEL}.plist").expanduser()


def log_path() -> Path:
    return Path("~/Library/Logs/locutus/interplex.log").expanduser()


def build_plist(program: Path) -> bytes:
    """Starts at login and again a minute after any exit. Holds no credentials."""
    job = {
        "Label": LABEL,
        # caffeinate prevents idle sleep; closing the lid still stops the recording
        "ProgramArguments": ["/usr/bin/caffeinate", "-i", str(program), "record"],
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 60,
        "StandardOutPath": str(log_path()),
        "StandardErrorPath": str(log_path()),
    }
    if extra := {k: v for k, v in os.environ.items() if k.startswith("LOCUTUS_")}:
        job["EnvironmentVariables"] = extra
    return plistlib.dumps(job)


def _uv(*args: str) -> str:
    uv = os.environ.get("UV") or shutil.which("uv")  # `uv run` sets UV to its own path
    if not uv:
        raise RuntimeError("uv not found on the PATH")
    done = subprocess.run([uv, *args], capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f"uv {' '.join(args[:2])} failed: {done.stderr.strip()}")
    return done.stdout


def _launchctl(*args: str, check: bool = True) -> None:
    subprocess.run(["launchctl", *args], check=check, capture_output=not check)


def install() -> str:
    """macOS hides Documents from background jobs, and a job run from the repo would change with
    every branch, so the package is installed as a uv tool with the versions of uv.lock."""
    source = Path(__file__).resolve().parents[2]
    if sys.platform != "darwin" or not (source / "pyproject.toml").exists():
        raise RuntimeError("install-job works on macOS, run from the repo")
    with tempfile.TemporaryDirectory() as tmp:
        locked = Path(tmp) / "constraints.txt"
        locked.write_text(
            _uv("export", "--quiet", "--project", str(source), "--package", "interplex",
                "--frozen", "--no-emit-workspace", "--no-hashes")
        )  # fmt: skip
        python = f"{sys.version_info.major}.{sys.version_info.minor}"
        _uv("tool", "install", "--reinstall", "--python", python,
            "--constraints", str(locked), str(source))  # fmt: skip
    program = Path(_uv("tool", "dir").strip()) / "interplex" / "bin" / "interplex"
    for path in (log_path(), plist_path()):
        path.parent.mkdir(parents=True, exist_ok=True)
    _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}", check=False)  # replace an older one
    plist_path().write_bytes(build_plist(program))
    _launchctl("bootstrap", f"gui/{os.getuid()}", str(plist_path()))
    return f"installed {plist_path()}: records now and from every login\nlog: {log_path()}"


def uninstall() -> str:
    _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}", check=False)
    plist_path().unlink(missing_ok=True)
    if "interplex " in _uv("tool", "list"):
        _uv("tool", "uninstall", "interplex")
    return "job removed; the data is untouched"
