"""The Windows installer: what it asks the program, how it counts versions, and what goes into it."""
from contextlib import closing
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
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
            ipc.whose(root, sys.prefix)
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
    (root / "open-0123456789ab.html").touch()
    assert leave(root) == desktop.STOPPED
    assert not (root / "STOP").exists() and not (root / "open-0123456789ab.html").exists()


def test_quit_says_when_the_broker_does_not_stop(root, broker, monkeypatch):
    monkeypatch.setattr(desktop, "STOP_SECONDS", .3)
    broker.clear()
    assert leave(root) == desktop.STILL_STOPPING and (root / "PAUSE").exists()      # so the installer starts it again
    (root / "STOP").touch()
    assert leave(root) == desktop.STUCK         # the owner wants it off, so nobody does


def test_the_start_after_an_update_waits_for_the_one_that_still_stops(root, broker, monkeypatch):
    monkeypatch.setattr(desktop, "STOP_SECONDS", .3)
    broker.clear()
    assert leave(root) == desktop.STILL_STOPPING
    monkeypatch.setattr(desktop, "STOP_SECONDS", 20)
    began = []
    monkeypatch.setattr(desktop, "serve", lambda root: began.append(ipc.let_go(root, 0)))
    threading.Timer(.5, broker.set).start()
    assert desktop.main(["--profile", str(root), "--after-setup", "serve"]) is None and began == [True]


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
    assert dashboard.older() is None            # some other folder of this name
    (old / "Scripts").mkdir()
    (old / "Scripts/pythonw.exe").touch()
    (old / "Lib/site-packages/voice_broker").mkdir(parents=True)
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
    for odd in ("0.70000.0", "0.1.0a31", "0.1.0b0", "0.1", "0.1.0.dev1", "1.0.0+x"):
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
    for name in ("STOPPED", "WORKING", "STUCK", "STOPPED_BUT_WORKING", "STILL_STOPPING"):
        assert re.search(rf"^  {name} = {getattr(desktop, name)};$", script, re.M)
    assert f"MUTEX = '{desktop.SETUP_MUTEX}'" in script and f"SetupMutex={desktop.SETUP_MUTEX}" in script
    assert dashboard.UNINSTALL_KEY in script
    assert dashboard.autostart.RUN_KEY in script and f"'{dashboard.autostart.NAME}'" in script


def test_only_the_installer_counts_as_installed():
    assert not dashboard.installed()
    if os.name != "nt":
        assert dashboard.older() is None


def test_quit_keeps_a_stop_of_the_owner(root, broker):
    """It would not start again after an update, and nobody should be told that this went wrong."""
    broker.clear()
    (root / "STOP").touch()
    threading.Timer(.3, broker.set).start()
    assert leave(root) == desktop.WAS_OFF and (root / "STOP").exists() and not (root / "PAUSE").exists()


def test_quit_says_that_it_stopped_even_if_an_agent_began_late(root, broker, monkeypatch):
    """Otherwise nobody would know that the broker has to be started again."""
    answers = iter([False, True])
    monkeypatch.setattr(sessions, "working", lambda state: next(answers))
    assert leave(root) == desktop.STOPPED_BUT_WORKING


def test_quit_only_removes_its_own_links(root):
    for name in ("open-0123456789ab.html", "open-letter.html"):
        (root / name).touch()
    assert leave(root) == desktop.WAS_OFF
    assert not (root / "open-0123456789ab.html").exists() and (root / "open-letter.html").exists()


def test_every_session_counts_not_only_the_last_fifty(root, monkeypatch):
    managed = root / "managed"
    monkeypatch.setattr(sessions, "STATE", managed)
    with closing(sessions.database()) as db, db:
        for n in range(70):
            db.execute("INSERT INTO sessions(gen,agent,name,folder,turn,status,started,launched) VALUES(?,'codex',?,'/w',?,?,?,?)",
                       (f"g{n}", f"n{n}", f"t{n}", "idle" if n else "starting", n, time.time()))
    assert sessions.working(managed)


@pytest.mark.skipif(os.name != "nt", reason="Windows' own sign that an installer runs")
def test_nothing_starts_while_the_installer_works(root, capsys):
    import ctypes
    kernel = ctypes.WinDLL("kernel32")
    kernel.CreateMutexW.restype = ctypes.c_void_p
    assert not desktop.in_setup()
    handle = kernel.CreateMutexW(None, False, desktop.SETUP_MUTEX)
    try:
        assert desktop.in_setup() and desktop.main(["--profile", str(root), "serve"]) == 1
        assert "being installed" in capsys.readouterr().err
        assert desktop.main(["--profile", str(root), "quit"]) == desktop.WAS_OFF
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))
    assert not desktop.in_setup()


def test_the_list_of_checksums_finds_what_is_missing_or_changed(tmp_path):
    spec = importlib.util.spec_from_file_location("check", WINDOWS / "check.py")
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)
    (tmp_path / "python").mkdir()
    for name in ("check.py", "python/one.dll", "python/ü two.py"):
        (tmp_path / name).write_text(name, encoding="utf-8")
    assert check.damaged(tmp_path) == [check.LIST]
    listed = check.listing(tmp_path).encode()
    (tmp_path / check.LIST).write_bytes(listed)
    assert check.damaged(tmp_path) == [] == check.damaged(tmp_path, hashlib.sha256(listed).hexdigest())
    assert check.damaged(tmp_path, "0" * 64) == [check.LIST]
    lines = listed.splitlines(keepends=True)
    for short in (b"", b"end 0\n", listed[:100], b"".join(lines[:-1]), b"".join(lines[:-2]), b"".join(lines[1:])):
        (tmp_path / check.LIST).write_bytes(short)
        assert check.damaged(tmp_path) == [check.LIST]
    (tmp_path / check.LIST).write_bytes(listed)
    (tmp_path / "python/more.pyc").touch()                  # Python writes these itself
    (tmp_path / "python/one.dll").unlink()
    (tmp_path / "python/ü two.py").write_text("changed")
    assert check.damaged(tmp_path) == ["python/one.dll", "python/ü two.py"]


def test_a_page_that_saves_is_waited_for_and_is_no_broker(root, monkeypatch):
    begun = threading.Event()

    def saves():
        with desktop.changing(root):
            begun.set()
            time.sleep(.3)
    thread = threading.Thread(target=saves)
    thread.start()
    begun.wait(5)
    assert leave(root) == desktop.WAS_OFF and not (root / "PAUSE").exists()
    thread.join(5)


def test_somebody_at_the_terminal_is_no_broker_however_long_it_takes(root, monkeypatch):
    monkeypatch.setattr(desktop, "STOP_SECONDS", .5)
    begun, done = threading.Event(), threading.Event()

    def types():
        with desktop.changing(root):
            begun.set()
            done.wait(10)
    thread = threading.Thread(target=types)
    thread.start()
    begun.wait(5)
    assert leave(root) == desktop.STUCK and not (root / "PAUSE").exists()       # so an update waits, and starts nothing afterwards
    done.set()
    thread.join(5)
    assert leave(root) == desktop.WAS_OFF


def test_a_broker_of_another_installation_is_left_alone(root, broker):
    ipc.whose(root, "/somewhere/else")
    assert leave(root) == desktop.WAS_OFF and not ipc.let_go(root, 0) and not (root / "PAUSE").exists()


def test_the_broker_says_whose_it_is_and_the_next_one_with_the_lock_clears_that(root):
    threading.Thread(target=lambda: desktop.serve(root), daemon=True).start()
    until = time.monotonic() + 10
    while ipc.whose(root) != sys.prefix and time.monotonic() < until:
        time.sleep(.05)
    assert ipc.whose(root) == sys.prefix and leave(root) == desktop.STOPPED
    ipc.whose(root, "left over from a crash")
    with ipc.owner(root):
        assert ipc.whose(root) == ""


def test_the_installer_is_noticed_also_after_the_first_look(root, monkeypatch):
    """The page looked before the installer began, and gets the lock after it."""
    answers = iter((False, True))
    monkeypatch.setattr(desktop, "in_setup", lambda: next(answers))
    prefs = dashboard.workflow.load(root)
    with pytest.raises(dashboard.Problem, match="installed, updated or removed"):
        dashboard.Panel(root).act(dict(op="save", prefs=dict(prefs, window=10), revision=dashboard.revision(prefs)))
    assert dashboard.workflow.load(root) == prefs


def test_quit_keeps_its_answer_when_a_link_cannot_be_deleted(root, broker, monkeypatch):
    link = root / "open-0123456789ab.html"
    link.touch()

    def held(path, missing_ok=False, unlink=Path.unlink):
        if path == link:
            raise PermissionError
        unlink(path, missing_ok=missing_ok)
    monkeypatch.setattr(Path, "unlink", held)
    assert leave(root) == desktop.STOPPED


def test_the_page_changes_nothing_while_the_installer_works(root, monkeypatch):
    panel = dashboard.Panel(root)
    monkeypatch.setattr(desktop, "in_setup", lambda: True)
    for op in dashboard.CHANGES:
        with pytest.raises(dashboard.Problem, match="installed, updated or removed"):
            panel.act({"op": op})
    assert panel.act({"op": "status"})["online"] is False


# -- the entries for winget and the MCP registry --------------------------------------------------------

def winget():
    spec = importlib.util.spec_from_file_location("winget_entry", BASE / "packaging/winget/entry.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def lines(text):
    """The entry's own lines, without its comments."""
    return [line.strip() for line in text.splitlines() if not line.lstrip().startswith("#")]


def test_the_winget_entry_is_made_from_the_released_file(tmp_path, monkeypatch):
    import urllib.error
    tool, version, program = winget(), "0.2.0b3", b"MZ made up"
    checksum, asked = hashlib.sha256(program).hexdigest(), []
    address = "https://github.com/FriedrichHi/voice-broker/releases/download/v0.2.0b3/VoiceBroker-0.2.0b3-Setup.exe"
    release = {"https://api.github.com/repos/FriedrichHi/voice-broker/releases/tags/v0.2.0b3": b'{"published_at": "2027-02-03T23:59:00Z"}',
               address: program}

    def fetch(url):
        asked.append(url)
        if url not in release:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        return release[url]
    monkeypatch.setattr(tool, "fetch", fetch)
    monkeypatch.setattr(tool.build, "version", lambda: version)
    tool.main(checksum.upper(), tmp_path / "made")
    folder = tmp_path / "made/manifests/f/FriedrichHirler/VoiceBroker/0.2.0.33"
    files = {path.name: lines(path.read_text(encoding="utf-8")) for path in folder.iterdir()}
    assert set(files) == {"FriedrichHirler.VoiceBroker" + end for end in (".yaml", ".installer.yaml", ".locale.en-US.yaml")}
    assert not any(re.search(r"@[A-Z_0-9]+@", line) for text in files.values() for line in text)
    assert all("PackageVersion: 0.2.0.33" in text for text in files.values())
    installer = files["FriedrichHirler.VoiceBroker.installer.yaml"]
    assert "InstallerUrl: " + address in installer and address in asked
    assert "InstallerSha256: " + checksum.upper() in installer and "ReleaseDate: 2027-02-03" in installer

    release[address] = b"MZ another build"
    with pytest.raises(SystemExit, match="not the one that was tried"):
        tool.main(checksum, tmp_path / "another")
    del release[address]
    with pytest.raises(SystemExit, match="404"):
        tool.main(checksum, tmp_path / "another")
    assert not (tmp_path / "another").exists()


def test_the_winget_entry_says_what_the_installer_does():
    entry = lines((BASE / "packaging/winget/FriedrichHirler.VoiceBroker.installer.yaml").read_text(encoding="utf-8"))
    locale = lines((BASE / "packaging/winget/FriedrichHirler.VoiceBroker.locale.en-US.yaml").read_text(encoding="utf-8"))
    script = (WINDOWS / "voice-broker.iss").read_text(encoding="utf-8")
    setup = script.splitlines()
    product = re.search(r"^AppId=\{(\{[0-9A-F-]+\})$", script, re.M)[1] + "_is1"
    assert f"ProductCode: '{product}'" in entry and "InstallerType: inno" in entry
    assert "PrivilegesRequired=lowest" in setup and "Scope: user" in entry and "ElevationRequirement: elevationProhibited" in entry
    assert "ArchitecturesAllowed=x64compatible" in setup and "- Architecture: x64" in entry
    assert "AppVersion={#WindowsVersion}" in setup
    assert "OutputBaseFilename=VoiceBroker-{#Version}-Setup" in setup and winget().FILE.endswith("/VoiceBroker-{0}-Setup.exe")
    # winget installs without showing anything, and nobody opens the program then.
    assert {"- interactive", "- silent", "- silentWithProgress"} <= set(entry)
    opens = [line for line in setup if "Flags: postinstall" in line]
    assert opens and all("skipifsilent" in line for line in opens)
    # 7 is Inno Setup's own number for a no from PrepareToInstall, and try-as-user.ps1 sees it. 9 is ours.
    own = re.search(r"^  NOT_FINISHED = (\d+);", script, re.M)[1]
    answers = [tuple(line.partition(": ")[2] for line in entry[i:i + 2]) for i, line in enumerate(entry) if line.startswith("- InstallerReturnCode")]
    assert answers == [("7", "packageInUse"), (own, "custom")]
    assert "Publisher: " + re.search(r"^AppPublisher=(.+)$", script, re.M)[1] in locale
    assert '#define Name "Voice Broker"' in setup and "UninstallDisplayName={#Name}" in setup and "PackageName: Voice Broker" in locale
    guide = (BASE / "docs/desktop.md").read_text(encoding="utf-8")
    assert "## When winget says that it failed\n" in guide and "\n| 7 | " in guide and f"\n| {own} | " in guide
    assert sum(line.endswith("docs/desktop.md#when-winget-says-that-it-failed") for line in entry) == 2


def test_the_registry_entry_fits_the_package():
    server = json.loads((BASE / "packaging/mcp/server.json").read_text(encoding="utf-8"))
    package = tomllib.loads((BASE / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    only, = server["packages"]
    assert server["version"] == only["version"] == package["version"]
    assert only["identifier"] == package["name"] and package["name"] in package["scripts"]
    assert only["runtimeHint"] == "uvx" and only["transport"] == {"type": "stdio"}
    assert [(a["name"], a["value"]) for a in only["runtimeArguments"]] == [("--python", "3.13")]
    assert [a["value"] for a in only["packageArguments"]] == ["mcp"]
    assert f"<!-- mcp-name: {server['name']} -->" in (BASE / "README.md").read_text(encoding="utf-8")
