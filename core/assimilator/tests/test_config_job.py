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
    raw = _job.build_plist(Path("/opt/tools/bin/assimilate"))
    job = plistlib.loads(raw)
    assert b"db-secret" not in raw
    assert job["EnvironmentVariables"] == {"LOCUTUS_DATA_ROOT": "/Volumes/ssd"}
    assert job["RunAtLoad"] and job["StartCalendarInterval"] == {"Hour": 10, "Minute": 10}
    assert job["ProgramArguments"][-2:] == ["update", "--wait"]
    assert all(Path(p).is_absolute() for p in (job["ProgramArguments"][0], job["ProgramArguments"][2]))


def test_job_needs_the_env_file(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(_cli, "ENV_FILE", tmp_path / "none.env")
    assert _cli.main(["install-job"]) == 1


@pytest.fixture
def mac(monkeypatch, tmp_path):
    """A Mac with the repo in Documents; uv and launchctl only record what they are asked."""
    home, calls = tmp_path / "home", []
    source = home / "Documents/GitHub/locutus-lob/core/assimilator"
    tools = home / ".local/share/uv/tools"

    def uv(*args):
        calls.append(("uv", *args))
        if args[:2] == ("tool", "install"):
            copy = tools / "assimilator/bin/assimilate"
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.touch()
        return {"dir": f"{tools}\n", "list": "assimilator v0.1.0\n"}.get(args[1], "")

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(_job.sys, "platform", "darwin")
    monkeypatch.setattr(_job, "_source", lambda: source)
    monkeypatch.setattr(_job, "_uv", uv)
    monkeypatch.setattr(_job, "_launchctl", lambda *a, check=True: calls.append(a))
    return home, calls


def test_repo_in_documents_gets_a_copy_outside(mac):
    home, calls = mac
    _job.install()
    program = plistlib.loads(_job.plist_path().read_bytes())["ProgramArguments"][2]
    assert Path(program).exists() and not Path(program).is_relative_to(home / "Documents")
    assert [c[0] for c in calls][-2:] == ["bootout", "bootstrap"]


def test_failed_copy_leaves_the_old_job_alone(mac, monkeypatch):
    _, calls = mac
    _job.plist_path().parent.mkdir(parents=True)
    _job.plist_path().write_text("old")

    def broken(*args):
        raise RuntimeError("uv tool install failed: offline")

    monkeypatch.setattr(_job, "_uv", broken)
    with pytest.raises(RuntimeError, match="offline"):
        _job.install()
    assert _job.plist_path().read_text() == "old" and calls == []


def test_blocked_tool_folder_is_refused(mac, monkeypatch):
    home, calls = mac
    program = home / "Documents/tools/assimilate"
    program.parent.mkdir(parents=True)
    program.touch()
    monkeypatch.setattr(_job, "make_copy", lambda source: program)
    with pytest.raises(RuntimeError, match="UV_TOOL_DIR"):
        _job.install()
    assert calls == []


def test_uninstall_removes_job_and_copy(mac):
    _, calls = mac
    _job.install()
    _job.uninstall()
    assert not _job.plist_path().exists()
    assert ("uv", "tool", "uninstall", "assimilator") in calls
