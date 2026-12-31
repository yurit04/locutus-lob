"""The macOS LaunchAgent that keeps the store current."""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

LABEL = "com.locutus-lob.assimilate"
HOUR, MINUTE = 10, 10  # local time; a run missed while asleep starts on wake


def plist_path() -> Path:
    return Path(f"~/Library/LaunchAgents/{LABEL}.plist").expanduser()


def log_path() -> Path:
    return Path("~/Library/Logs/locutus/assimilate.log").expanduser()


def build_plist(program: Path) -> bytes:
    """Runs at login and daily. Holds no credentials: the job reads the env file itself."""
    job = {
        "Label": LABEL,
        # caffeinate keeps the Mac from idle-sleeping in the middle of a download
        "ProgramArguments": ["/usr/bin/caffeinate", "-i", str(program), "update", "--wait"],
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


def _source() -> Path | None:
    """The package's folder in the repo, or None when running from an installed copy."""
    folder = Path(__file__).resolve().parents[2]
    return folder if (folder / "pyproject.toml").exists() else None


def _uv(*args: str) -> str:
    uv = os.environ.get("UV") or shutil.which("uv")  # `uv run` sets UV to its own path
    if not uv:
        raise RuntimeError("uv not found on the PATH")
    done = subprocess.run([uv, *args], capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f"uv {' '.join(args[:2])} failed: {done.stderr.strip()}")
    return done.stdout


def make_copy(source: Path) -> Path:
    """Install the package outside the repo, with the versions of uv.lock; returns its program.

    macOS hides Desktop, Documents and Downloads from background jobs, and a job that ran from
    the repo would change with every branch switch.
    """
    with tempfile.TemporaryDirectory() as tmp:
        locked = Path(tmp) / "constraints.txt"
        locked.write_text(
            _uv("export", "--quiet", "--project", str(source), "--package", "assimilator",
                "--frozen", "--no-emit-workspace", "--no-hashes")
        )  # fmt: skip
        python = f"{sys.version_info.major}.{sys.version_info.minor}"
        _uv("tool", "install", "--reinstall", "--python", python,
            "--constraints", str(locked), str(source))  # fmt: skip
    return Path(_uv("tool", "dir").strip()) / "assimilator" / "bin" / "assimilate"


def install() -> str:
    if sys.platform != "darwin":
        raise RuntimeError("install-job supports macOS only; elsewhere, schedule `assimilate update`")
    source = _source()
    program = make_copy(source) if source else Path(sys.prefix) / "bin" / "assimilate"
    if not program.exists():
        raise RuntimeError(f"{program} not found")
    protected = [Path.home() / d for d in ("Desktop", "Documents", "Downloads")]
    if any(program.is_relative_to(d) for d in protected):
        raise RuntimeError(
            f"{program} is in a folder macOS hides from background jobs; "
            "set UV_TOOL_DIR to a folder outside Desktop, Documents and Downloads"
        )
    log_path().parent.mkdir(parents=True, exist_ok=True)
    path = plist_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}", check=False)  # replace an older one
    path.write_bytes(build_plist(program))
    _launchctl("bootstrap", f"gui/{os.getuid()}", str(path))
    return (
        f"installed {path}: runs {program} now, at login and daily at {HOUR}:{MINUTE:02}\n"
        f"log: {log_path()}"
    )


def uninstall() -> str:
    _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}", check=False)
    plist_path().unlink(missing_ok=True)
    if "assimilator " in _uv("tool", "list"):
        _uv("tool", "uninstall", "assimilator")
    return "job removed; the data is untouched"
