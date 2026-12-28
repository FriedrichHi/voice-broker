"""Starting with the computer: off at first, and only our own entry is ever touched."""
import os
from pathlib import Path
import plistlib
import subprocess
import sys
from types import SimpleNamespace

import pytest

from voice_broker import autostart, server
from voice_broker.desktop import location
from voice_broker.problems import Problem



@pytest.fixture(params=["linux", "darwin"])
def system(request, tmp_path, monkeypatch):
    if os.name == "nt":
        pytest.skip("files on Linux and macOS")
    monkeypatch.setattr(autostart, "sys", SimpleNamespace(platform=request.param, executable='/opt/a "b" $c/python', prefix="/opt"))
    monkeypatch.setattr(autostart.Path, "home", lambda: tmp_path)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    return request.param


def test_on_and_off(system):
    file = autostart._file()
    assert autostart.state(location()) == "off" and not file.exists()
    autostart.switch(True, location())
    autostart.switch(True, location())
    assert autostart.state(location()) == "on"
    if system == "darwin":
        assert plistlib.loads(file.read_bytes())["ProgramArguments"] == [autostart.program(), *autostart.serve(location())]
    else:
        line = next(l for l in file.read_text().splitlines() if l.startswith("Exec="))
        # First the file format takes away one level of backslashes, then the command line is split.
        said = subprocess.run(["sh", "-c", "printf '%s\\n' " + line[5:].replace("\\\\", "\\")], capture_output=True, text=True)
        assert said.stdout.splitlines() == [autostart.program(), *autostart.serve(location())]
    autostart.switch(False, location())
    autostart.switch(False, location())
    assert autostart.state(location()) == "off" and not file.exists()


def test_an_entry_of_somebody_else_stays(system):
    file = autostart._file()
    file.parent.mkdir(parents=True)
    file.write_text("mine")
    assert autostart.state(location()) == "other"
    for on in (True, False):
        with pytest.raises(Problem, match="didn't make"):
            autostart.switch(on, location())
    assert file.read_text() == "mine"


def test_another_profile_is_named_and_kept_apart(system):
    other = Path("/data/second one")
    assert autostart.serve(other)[-3:] == ["--profile", str(other), "serve"] and "--profile" not in autostart.serve(location())
    autostart.switch(True, other)
    assert autostart.state(other) == "on" and autostart.state(location()) == "other"
    with pytest.raises(Problem):
        autostart.switch(True, location())


def test_a_damaged_entry_is_not_ours(system):
    file = autostart._file()
    file.parent.mkdir(parents=True)
    for damaged in (b"<?xml version='1.0'?><plist><dict>", b"\xff\xfe", b"",
                    b"<?xml version='1.0'?><plist version='1.0'><date>not a date</date></plist>"):
        file.write_bytes(damaged)
        assert autostart.state(location()) == "other"


@pytest.mark.skipif(os.name != "nt", reason="the registry")
def test_on_windows(monkeypatch):
    monkeypatch.setattr(autostart, "NAME", "VoiceBrokerTest")
    monkeypatch.setattr(autostart, "RUN_KEY", r"Software\VoiceBrokerTest")
    import winreg
    try:
        assert autostart.state(location()) == "off"
        assert autostart._task() is False               # asks the real Windows
        monkeypatch.setattr(autostart, "_task", lambda: None)
        assert autostart.state(location()) == "unknown"
        monkeypatch.setattr(autostart, "_task", lambda: True)
        assert autostart.state(location()) == "task" and autostart.state(Path("C:/second")) == "off"
        with pytest.raises(Problem, match="unlogin"):
            autostart.switch(True, location())
        monkeypatch.setattr(autostart, "_task", lambda: False)
        autostart.switch(True, location())
        monkeypatch.setattr(autostart, "_task", lambda: True)
        assert autostart.state(location()) == "both"
        monkeypatch.setattr(autostart, "_task", lambda: None)
        assert autostart.state(location()) == "perhaps"
        monkeypatch.setattr(autostart, "_task", lambda: True)
        autostart.switch(False, location())
        assert autostart.state(location()) == "task"
        monkeypatch.setattr(autostart, "_task", lambda: False)
        autostart.switch(True, location())
        assert autostart.state(location()) == "on"
        autostart.switch(False, location())
        assert autostart.state(location()) == "off"
        autostart._registry(location(), value="something else")
        assert autostart.state(location()) == "other"
        with pytest.raises(Problem):
            autostart.switch(False, location())
    finally:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, autostart.RUN_KEY)


@pytest.mark.parametrize("failed", ["whoami", "schtasks"])
def test_a_helper_that_failed_is_not_believed(monkeypatch, failed):
    """However good its answer looks. Then Windows doesn't say, and nothing is switched."""
    answers = {"whoami": '"pc\\person","S-1-5-21-1"\n', "schtasks": '"\\VoiceBroker-S-1-5-21-1","N/A","Ready"\n'}
    broken = []
    monkeypatch.setattr(autostart.subprocess, "CREATE_NO_WINDOW", 0, raising=False)
    monkeypatch.setattr(autostart.subprocess, "run", lambda command, **_: SimpleNamespace(
        stdout=answers[command[0]], returncode=int(command[0] in broken)))
    assert autostart._task() is True
    broken.append(failed)
    assert autostart._task() is None


def test_the_package_name_alone_starts_the_connection(monkeypatch):
    """An MCP client only knows `voice-broker`. Without `mcp` it stays the Linux service."""
    from voice_broker import desktop
    asked = []
    monkeypatch.setattr(desktop, "main", lambda argv: asked.append(argv) or 0)
    monkeypatch.setattr(sys, "argv", ["voice-broker", "mcp"])
    with pytest.raises(SystemExit) as done:
        server.main()
    assert asked == [["mcp"]] and not done.value.code
