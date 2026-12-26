"""Starting with the computer: off at first, and only our own entry is ever touched."""
import os
from pathlib import Path
import plistlib
import subprocess
import sys
from types import SimpleNamespace

import pytest

from voice_broker import autostart, server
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
    assert autostart.state() == "off" and not file.exists()
    autostart.switch(True)
    autostart.switch(True)
    assert autostart.state() == "on"
    if system == "darwin":
        assert plistlib.loads(file.read_bytes())["ProgramArguments"] == [autostart.program(), *autostart.SERVE]
    else:
        line = next(l for l in file.read_text().splitlines() if l.startswith("Exec="))
        # First the file format takes away one level of backslashes, then the command line is split.
        said = subprocess.run(["sh", "-c", "printf '%s\\n' " + line[5:].replace("\\\\", "\\")], capture_output=True, text=True)
        assert said.stdout.splitlines() == [autostart.program(), *autostart.SERVE]
    autostart.switch(False)
    autostart.switch(False)
    assert autostart.state() == "off" and not file.exists()


def test_an_entry_of_somebody_else_stays(system):
    file = autostart._file()
    file.parent.mkdir(parents=True)
    file.write_text("mine")
    assert autostart.state() == "other"
    for on in (True, False):
        with pytest.raises(Problem, match="didn't make"):
            autostart.switch(on)
    assert file.read_text() == "mine"


@pytest.mark.skipif(os.name != "nt", reason="the registry")
def test_on_windows(monkeypatch):
    monkeypatch.setattr(autostart, "NAME", "VoiceBrokerTest")
    monkeypatch.setattr(autostart, "RUN_KEY", r"Software\VoiceBrokerTest")
    import winreg
    try:
        assert autostart.state() == "off"
        autostart.switch(True)
        assert autostart.state() == "on"
        autostart.switch(False)
        assert autostart.state() == "off"
        autostart._registry(value="something else")
        assert autostart.state() == "other"
        with pytest.raises(Problem):
            autostart.switch(False)
    finally:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, autostart.RUN_KEY)


def test_the_package_name_alone_starts_the_connection(monkeypatch):
    """An MCP client only knows `voice-broker`. Without `mcp` it stays the Linux service."""
    from voice_broker import desktop
    asked = []
    monkeypatch.setattr(desktop, "main", lambda argv: asked.append(argv) or 0)
    monkeypatch.setattr(sys, "argv", ["voice-broker", "mcp"])
    with pytest.raises(SystemExit) as done:
        server.main()
    assert asked == [["mcp"]] and not done.value.code
