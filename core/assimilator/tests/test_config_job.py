from __future__ import annotations

import plistlib
from pathlib import Path

import pytest
from assimilator import _cli, _job, load_settings
from assimilator._config import read_env_file


def write_env(path: Path, text: str, mode: int = 0o600) -> Path:
    path.write_text(text)
    path.chmod(mode)
    return path


def test_env_file(tmp_path):
    path = write_env(tmp_path / "x.env", "# note\nexport A='1'\nB=\"two\"\n\nC = x=y\n")
    assert read_env_file(path) == {"A": "1", "B": "two", "C": "x=y"}
    assert read_env_file(tmp_path / "missing.env") == {}


def test_env_file_others_can_read_is_refused(tmp_path):
    path = write_env(tmp_path / "x.env", "DATABENTO_API_KEY=x", 0o644)
    with pytest.raises(PermissionError, match="chmod 600"):
        read_env_file(path)


def test_settings_from_the_environment(tmp_path, monkeypatch):
    for name in ("LOCUTUS_DATA_ROOT", "LOCUTUS_DISK_LIMIT_GB", "LOCUTUS_WORKERS"):
        monkeypatch.delenv(name, raising=False)
    env = write_env(tmp_path / "x.env", f"LOCUTUS_DATA_ROOT={tmp_path}\nLOCUTUS_DISK_LIMIT_GB=100\n")
    assert load_settings(tmp_path / "none").root == Path.home() / "market_data/databento/GLBX.MDP3"
    s = load_settings(env)
    assert s.root == tmp_path / "databento/GLBX.MDP3"
    assert (s.limit_bytes, s.warn_bytes) == (100 * 10**9, 80 * 10**9)
    monkeypatch.setenv("LOCUTUS_DISK_LIMIT_GB", "500")  # the environment wins
    assert load_settings(env).limit_bytes == 500 * 10**9


def test_job_file(monkeypatch):
    monkeypatch.setenv("DATABENTO_API_KEY", "db-secret")
    monkeypatch.setenv("LOCUTUS_DATA_ROOT", "/Volumes/ssd")
    raw = _job.build_plist()
    job = plistlib.loads(raw)
    assert b"db-secret" not in raw
    assert job["EnvironmentVariables"] == {"LOCUTUS_DATA_ROOT": "/Volumes/ssd"}
    assert job["RunAtLoad"] and job["StartCalendarInterval"] == {"Hour": 10, "Minute": 10}
    assert job["ProgramArguments"][-2:] == ["update", "--wait"]
    assert all(Path(p).is_absolute() for p in (job["ProgramArguments"][0], job["ProgramArguments"][2]))


def test_job_needs_the_env_file(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(_cli, "ENV_FILE", tmp_path / "none.env")
    assert _cli.main(["install-job"]) == 1
