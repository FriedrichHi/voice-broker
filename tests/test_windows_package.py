"""The Windows installer: what it asks the program, how it counts versions, and what goes into it."""
from contextlib import closing
import importlib.util
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
import tomllib
from types import SimpleNamespace

import pytest

from voice_broker import dashboard, desktop, desktop_ipc as ipc
from voice_broker.workers import managed_sessions as sessions

BASE = Path(__file__).resolve().parents[1]
WINDOWS = BASE / "packaging/windows"


@pytest.fixture
def root(tmp_path):
    root = tmp_path.resolve() / "profile"
    desktop.initialize(root)
    return root


def leave(root):
    return desktop.run(SimpleNamespace(profile=root, command="quit"))


@pytest.fixture
def broker(root):
    """Something that holds the lock and lets go when asked, as the broker does."""
    held, obeys = threading.Event(), threading.Event()
    obeys.set()

    def hold():
        with ipc.owner(root):
            held.set()
            while not (ipc.Off(root).exists() and obeys.is_set()):
                time.sleep(.01)
    thread = threading.Thread(target=hold)
    thread.start()
    held.wait(5)
    yield obeys
    obeys.set()
    (root / "STOP").touch()
    thread.join(5)


def test_quit_without_a_profile_or_a_broker_changes_nothing(root, tmp_path):
    assert leave(tmp_path / "nothing") == desktop.WAS_OFF and not (tmp_path / "nothing").exists()
    assert leave(root) == desktop.WAS_OFF and not (root / "STOP").exists()


def test_quit_stops_the_broker_and_lets_it_start_again(root, broker):
    (root / "open-abc.html").touch()
    assert leave(root) == desktop.STOPPED
    assert not (root / "STOP").exists() and not (root / "open-abc.html").exists()


def test_quit_says_when_the_broker_does_not_stop(root, broker, monkeypatch):
    monkeypatch.setattr(desktop, "STOP_SECONDS", .3)
    broker.clear()
    assert leave(root) == desktop.STUCK


def test_quit_never_ends_a_working_agent(root, broker, monkeypatch):
    managed = root / "managed"
    monkeypatch.setattr(sessions, "STATE", managed)
    with closing(sessions.database()) as db, db:
        db.execute("INSERT INTO sessions(gen,agent,name,folder,turn,status,launched) VALUES('g','codex','n','/w','t','starting',?)",
                   (time.time(),))
    assert leave(root) == desktop.WORKING and not (root / "STOP").exists()      # not even its worker is up yet
    with closing(sessions.database()) as db, db:
        db.execute("UPDATE sessions SET status='idle'")
    with sessions.lease("t"):
        assert leave(root) == desktop.WORKING and not (root / "STOP").exists()
    assert leave(root) == desktop.STOPPED


def test_an_unreadable_session_list_counts_as_working(root):
    (root / "managed").mkdir()
    (root / "managed/sessions.db").write_text("damaged, but long enough to be looked at as a database" * 20)
    assert leave(root) == desktop.WORKING


@pytest.mark.skipif(os.name != "nt", reason="only Windows has an installer beside the source code")
def test_the_page_names_an_earlier_installation(root, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert dashboard.older() is None and "older" not in [p["id"] for p in dashboard.places(root)]
    old = tmp_path / "VoiceBrokerRuntime"
    old.mkdir()
    assert dashboard.older() == old and dashboard.places(root)[-1]["path"] == str(old)
    monkeypatch.setattr(dashboard.sys, "prefix", str(old))
    assert dashboard.older() is None            # it is the one that runs


@pytest.fixture(scope="module")
def build():
    spec = importlib.util.spec_from_file_location("windows_build", WINDOWS / "build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_versions_grow_in_the_right_order(build):
    order = ["0.1.0a7", "0.1.0a10", "0.1.0b1", "0.1.0rc1", "0.1.0", "0.1.1a1", "0.2.0"]
    numbers = [tuple(map(int, build.windows_version(v).split("."))) for v in order]
    assert numbers == sorted(set(numbers)) and numbers[0] == (0, 1, 0, 7) and numbers[4] == (0, 1, 0, 100)
    for odd in ("0.1.0a31", "0.1.0b0", "0.1", "0.1.0.dev1", "1.0.0+x"):
        with pytest.raises(ValueError):
            build.windows_version(odd)
    assert build.windows_version(build.version())


def test_what_goes_in_is_pinned_and_fits_the_program(build):
    pins = (WINDOWS / "requirements.txt").read_text()
    wanted = tomllib.loads((BASE / "pyproject.toml").read_text())["project"]["dependencies"]
    lines = re.findall(r"^(\S+==\S+)", pins, re.M)
    assert set(wanted) <= set(lines) and pins.count("--hash=sha256:") >= len(lines)
    assert build.SEARCH.startswith(f"python{build.SERIES}.zip") and len(build.PYTHON_SHA256) == 64


def test_the_installer_and_the_program_mean_the_same(build):
    script = (WINDOWS / "voice-broker.iss").read_text()
    assert "AppId={{71B5396C-F43C-4AFA-B969-69C9CAD3D5D2}" in script and "PrivilegesRequired=lowest" in script
    for name in ("STOPPED", "WORKING", "STUCK"):
        assert re.search(rf"^  {name} = {getattr(desktop, name)};$", script, re.M)
    assert dashboard.autostart.RUN_KEY in script and f"'{dashboard.autostart.NAME}'" in script


def test_only_the_installer_counts_as_installed():
    assert not dashboard.installed()
    if os.name != "nt":
        assert dashboard.older() is None


def test_quit_keeps_a_stop_of_the_owner(root, broker):
    broker.clear()
    (root / "STOP").touch()
    threading.Timer(.3, broker.set).start()
    assert leave(root) == desktop.STOPPED and (root / "STOP").exists() and not (root / "PAUSE").exists()
