"""Starting with a click: what the icon runs, the icon itself, and the files people double-click."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import struct
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import zlib

import pytest

from voice_broker import dashboard, desktop, desktop_ipc as ipc, icon
from voice_broker.problems import Said

BASE = Path(__file__).resolve().parents[1]


@pytest.fixture
def root(tmp_path):
    return tmp_path.resolve() / "App Support" / "Voice Broker"


@pytest.fixture
def said(monkeypatch):
    texts = []
    monkeypatch.setattr(desktop, "tell", texts.append)
    monkeypatch.setattr(desktop, "require_standard_user", lambda: None)
    return texts


def start(root):
    return desktop.run(SimpleNamespace(profile=root, command="open"))


def test_the_first_click_makes_the_profile_and_the_next_ones_keep_it(root, said, monkeypatch):
    opened = []
    monkeypatch.setattr(dashboard, "open_panel", lambda root, failed: opened.append(root))
    assert not start(root) and (root / "desktop.json").read_text() == '{"format":1}\n'
    (root / "desktop.json").write_text('{"format":1, "mine":true}')
    assert not start(root) and "mine" in (root / "desktop.json").read_text()
    assert opened == [root, root] and said == []


def test_a_first_start_that_was_cut_off_is_finished(root, said, monkeypatch):
    monkeypatch.setattr(dashboard, "open_panel", lambda root, failed: None)
    desktop.initialize(root)
    (root / "desktop.json").unlink()
    assert not start(root) and (root / "desktop.json").read_text() == desktop.EMPTY_PROFILE and said == []


def test_settings_that_come_back_meanwhile_are_kept(root, said, monkeypatch):
    monkeypatch.setattr(dashboard, "open_panel", lambda root, failed: None)
    desktop.initialize(root)
    settings = root / "desktop.json"
    settings.unlink()
    real = type(root).iterdir

    def restored(path):
        found = list(real(path))
        if path == root and restored.on:
            settings.write_text('{"format":1, "mine":true}')
        return iter(found)
    restored.on = False
    checked = desktop.check
    monkeypatch.setattr(desktop, "check", lambda path: (checked(path), setattr(restored, "on", True)))
    monkeypatch.setattr(type(root), "iterdir", restored)
    assert start(root) == 1 and settings.read_text() == '{"format":1, "mine":true}'   # the next click opens them


def test_a_profile_that_lost_its_settings_is_left_alone(root, said, monkeypatch):
    monkeypatch.setattr(dashboard, "open_panel", lambda root, failed: pytest.fail("opened"))
    desktop.initialize(root)
    (root / "desktop.json").unlink()
    for left in ("passkeys.db", "desktop.json"):
        (root / left).write_text("something of value" if left == "passkeys.db" else "")
        assert start(root) == 1 and "Move the folder" in said.pop()
        assert [f.name for f in root.iterdir()] == [left]
        (root / left).unlink()


def test_a_click_that_fails_hands_over_a_text_that_says_why(root, said, monkeypatch):
    def broken(*_, **__):
        raise Said("The settings file is damaged")
    monkeypatch.setattr(dashboard, "open_panel", broken)
    assert start(root) == 1
    assert len(said) == 1 and "The settings file is damaged" in said[0] and str(root) in said[0]


def test_a_click_that_fails_never_repeats_what_python_says(root, said, monkeypatch):
    monkeypatch.setattr(dashboard, "open_panel", lambda *_, **__: int("sample-topic"))
    assert start(root) == 1 and "(ValueError)" in said[0] and "sample-topic" not in said[0]


def test_an_unexpected_error_shows_its_kind_and_not_its_text(root, said, monkeypatch):
    def broken(*_, **__):
        raise OSError("/private/path and more")
    monkeypatch.setattr(dashboard, "open_panel", broken)
    assert start(root) == 1 and "OSError" in said[0] and "/private/path" not in said[0]


@pytest.mark.skipif(os.name == "nt" or sys.platform == "darwin", reason="Linux windows")
def test_a_computer_without_a_window_program_still_gets_the_text(monkeypatch, capsys):
    monkeypatch.setenv("PATH", "")
    desktop.tell("Something is wrong")
    assert "Something is wrong" in capsys.readouterr().err


@pytest.mark.parametrize("system,program", [("darwin", "osascript"), ("linux", "zenity")])
def test_the_window_gets_the_text_as_text(monkeypatch, system, program):
    ran = []
    monkeypatch.setattr(desktop, "os", SimpleNamespace(name="posix"))
    monkeypatch.setattr(desktop.sys, "platform", system)
    monkeypatch.setattr(desktop.subprocess, "run", lambda command, **_: ran.append(command) or SimpleNamespace(returncode=0))
    desktop.tell('Not "possible" <b>')
    assert len(ran) == 1 and ran[0][0] == program and ran[0][-1].endswith('Not "possible" <b>')
    assert program != "zenity" or "--no-markup" in ran[0]


def test_a_window_program_that_fails_is_not_the_last_word(monkeypatch):
    ran = []
    monkeypatch.setattr(desktop, "os", SimpleNamespace(name="posix"))
    monkeypatch.setattr(desktop.sys, "platform", "linux")
    monkeypatch.setattr(desktop.subprocess, "run", lambda command, **_: ran.append(command[0]) or SimpleNamespace(returncode=len(ran) < 2))
    desktop.tell("Not possible")
    assert ran == ["zenity", "kdialog"]


@pytest.mark.skipif(os.name != "nt", reason="the Windows window")
def test_the_window_on_windows(monkeypatch):
    import ctypes
    shown = []
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=SimpleNamespace(MessageBoxW=lambda *a: shown.append(a))))
    desktop.tell("Not possible")
    assert shown == [(None, "Not possible", "Voice Broker", 0x40)]


@pytest.mark.parametrize("answer", [False, OSError("no browser")])
def test_a_browser_that_does_not_open_is_told(monkeypatch, answer):
    def browser(address):
        if isinstance(answer, Exception):
            raise answer
        return answer
    texts = []
    monkeypatch.setattr(dashboard.webbrowser, "open", browser)
    dashboard.show("file:///private/open.html", texts.append)
    assert len(texts) == 1 and "file:///private/open.html" in texts[0]
    monkeypatch.setattr(dashboard.webbrowser, "open", lambda address: True)
    dashboard.show("file:///private/open.html", texts.append)
    assert len(texts) == 1


def test_a_busy_broker_is_not_called_stopped(root, monkeypatch):
    desktop.initialize(root)
    monkeypatch.setattr(ipc, "call", lambda *a, **k: {"outcome": "unknown"})
    assert (found := dashboard.status(root))["online"] and found["busy"]
    monkeypatch.setattr(ipc, "call", lambda *a, **k: ipc.LATE_QUESTION)     # it answered, only too late
    assert (found := dashboard.status(root))["online"] and found["busy"]
    monkeypatch.setattr(ipc, "call", lambda *a, **k: {"outcome": "unavailable"})
    assert not (found := dashboard.status(root))["online"] and not found["busy"]


def test_a_full_queue_is_busy_and_not_stopped(root):
    desktop.initialize(root)
    with closing(sqlite3.connect(root / "inbox.db")) as db:
        db.executescript("CREATE TABLE calls(ticket TEXT PRIMARY KEY, created REAL, body TEXT, answer TEXT);"
                         "CREATE TABLE heartbeat(stamp REAL);")
        db.execute("INSERT INTO heartbeat VALUES(?)", (time.time(),))
        db.executemany("INSERT INTO calls VALUES(?,?,'x',NULL)", [(str(n), time.time()) for n in range(ipc.MAX_WAITING)])
        db.commit()
        answer = ipc.call(root, {"op": "catalogue"})
        assert answer["outcome"] == "unavailable" and "Do not submit an earlier request again" in answer["say"]
        assert "This request was not sent" in ipc.call(root, {"op": "request", "request": {}})["say"]
        assert (found := dashboard.status(root))["online"] and found["busy"]
        db.execute("UPDATE heartbeat SET stamp=0")
        db.commit()
        assert not (found := dashboard.status(root))["online"] and not found["busy"]


def test_a_locked_mailbox_is_busy_and_not_stopped(root):
    """The page would hide Stop and an open window otherwise, while both still count."""
    desktop.initialize(root)
    with closing(sqlite3.connect(root / "inbox.db", isolation_level=None)) as db:
        db.executescript("CREATE TABLE calls(ticket TEXT PRIMARY KEY, created REAL, body TEXT, answer TEXT);"
                         "CREATE TABLE heartbeat(stamp REAL);")
        db.execute("INSERT INTO heartbeat VALUES(?)", (time.time(),))
        db.execute("BEGIN EXCLUSIVE")
        with ipc.owner(root):
            ipc.whose(root, sys.prefix)
            assert "This request was not sent" in ipc.call(root, {"op": "request", "request": {}}, timeout=.3)["say"]
            assert (found := dashboard.status(root))["online"] and found["busy"]
        # It crashed: its name is still there, its lock isn't. Then the page has to offer a start.
        assert ipc.whose(root) and not (found := dashboard.status(root))["online"] and not found["busy"]
        assert not ipc.whose(root)
        db.execute("ROLLBACK")
        assert db.execute("SELECT count(*) FROM calls").fetchone() == (0,)
    (root / "inbox.db").write_text("not a database, but long enough to be looked at as one" * 20)
    assert not (found := dashboard.status(root))["online"] and not found["busy"]


def test_the_command_for_a_terminal_can_show_something_there(root, tmp_path, monkeypatch):
    windowed, plain = tmp_path / "pythonw.exe", tmp_path / "python.exe"
    monkeypatch.setattr(sys, "executable", str(windowed))
    assert str(windowed) in desktop.command(root)       # better than a program that isn't there
    plain.touch()
    assert str(plain) in desktop.command(root) and str(windowed) not in desktop.command(root)


def test_the_icon_is_a_picture():
    data = icon.png(32)
    assert data[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", data[16:24]) == (32, 32)
    rows = zlib.decompress(data[data.index(b"IDAT") + 4:-16])
    assert len(rows) == 32 * (4 * 32 + 1)
    at = lambda x, y: tuple(rows[y * 129 + 1 + 4 * x:][:4])
    assert at(0, 0)[3] == 0 and at(16, 21) == (*icon.DECK, 255) and at(9, 12) == (*icon.TOWER, 255) and at(16, 4) == (*icon.GROUND, 255)
    whole = icon.ico(48)
    size, begin = struct.unpack("<II", whole[14:22])
    assert whole[6:8] == bytes([48, 48]) and whole[begin:] == icon.png(48) and len(whole) == begin + size


def test_the_page_learns_since_when_the_broker_runs(root):
    desktop.initialize(root)
    assert dashboard.status(root)["since"] is None
    stop = threading.Event()
    broker = type("B", (), {"stop_flag": root / "STOP", "load_config": lambda s: None, "_open_windows": lambda s, c: []})()
    thread = threading.Thread(target=ipc.serve, args=(root, broker, stop))
    began = time.time()
    thread.start()
    try:
        for _ in range(50):
            found = dashboard.status(root)
            if found["since"]:          # a slow computer may first only say that it is busy
                break
            time.sleep(.1)
        assert found["online"] and began - 1 <= found["since"] <= time.time()
    finally:
        stop.set()
        thread.join()


def test_the_files_to_double_click_lead_to_the_installers():
    windows = (BASE / "Voice Broker.cmd").read_bytes()
    assert windows.isascii() and windows.count(b"\n") == windows.count(b"\r\n") and rb'desktop\Windows.ps1" open' in windows
    script = (BASE / "desktop/Windows.ps1").read_bytes()
    assert script.isascii() and b"'open'" in script and b"Set-ExecutionPolicy" not in script + windows
    assert 'desktop/macOS.command" open' in (BASE / "Voice Broker.command").read_text()
    if os.name == "posix":
        assert os.access(BASE / "Voice Broker.command", os.X_OK)
        for shell, file in (("sh", "desktop/Linux.sh"), ("bash", "desktop/macOS.command"), ("bash", "Voice Broker.command")):
            subprocess.run([shell, "-n", str(BASE / file)], check=True)


@pytest.mark.skipif(sys.platform != "linux" or os.name == "posix" and os.getuid() == 0, reason="the Linux starter, as a normal user")
@pytest.mark.parametrize("version,refused", [("(3, 11)", True), ("(3, 12)", False)])
def test_linux_refuses_a_python_that_is_too_old(tmp_path, version, refused):
    """The real check, asked of a Python that says it is of this version. It can't make a venv, so nothing is installed."""
    tools = tmp_path / "bin"
    tools.mkdir()
    for name in ("sh", "id", "dirname"):
        (tools / name).symlink_to(Path("/usr/bin") / name)
    fake = tools / "python3"
    fake.write_text(f"""#!/bin/sh
[ "$2" = -c ] || exit 1
exec {sys.executable} -I -c "import sys; sys.version_info = {version}; exec(sys.argv[1])" "$3"
""")
    fake.chmod(0o755)
    done = subprocess.run(["sh", str(BASE / "desktop/Linux.sh")], env={"HOME": str(tmp_path), "PATH": str(tools)},
                          capture_output=True, text=True)
    assert done.returncode == 1 and ("Python 3.12 or newer" in done.stderr) == refused
    assert ("private folder" in done.stderr) != refused and "Nothing" in done.stderr and not (tmp_path / ".local").exists()


def test_the_page_and_the_icon_show_the_same_logo():
    page = (BASE / "voice_broker/ui/index.html").read_text()
    for *_, left, top, width, height, rounded in icon.SHAPES:
        if rounded:
            assert f'x="{left}" y="{top}" width="{width}" height="{height}" rx="{rounded}"' in page
    for colour in (icon.GROUND, icon.SOUND, icon.TOWER, icon.DECK):
        assert "#%02x%02x%02x" % colour in page


def test_the_windows_script_removes_only_its_own_icons():
    script = (BASE / "desktop/Windows.ps1").read_text()
    assert script.count("Remove-Item") == 1 and "-Recurse" not in script and script.count("'Voice Broker.lnk'") == 1
    assert "if (Test-OwnIcon $file) { Remove-Item -LiteralPath $file }" in script


@pytest.mark.skipif(sys.platform != "linux" or os.getuid() == 0, reason="the Linux starter, as a normal user")
@pytest.mark.parametrize("writable", [True, False])
def test_linux_opens_even_without_a_menu_entry(tmp_path, writable):
    runtime = tmp_path / ".local/share/voice-broker-runtime/bin"
    runtime.mkdir(parents=True)
    python = runtime / "python"             # stands for an installation that works; it writes down what it was asked
    python.write_text(f'#!/bin/sh\necho "$@" >> {tmp_path}/asked\n')
    python.chmod(0o755)
    menu = tmp_path / "menu"
    menu.mkdir(mode=0o755 if writable else 0o555)
    done = subprocess.run(["sh", str(BASE / "desktop/Linux.sh")], capture_output=True, text=True,
                          env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "XDG_DATA_HOME": str(menu)})
    assert done.returncode == 0 and (tmp_path / "asked").read_text().splitlines()[-1] == "-I -m voice_broker.desktop open"
    assert (menu / "applications/voice-broker.desktop").exists() == writable == ("No entry" not in done.stderr)
