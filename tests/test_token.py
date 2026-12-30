"""The access token on the disk. The pretend Windows runs everywhere, the real one only where it exists."""
import base64
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import os
from pathlib import Path
import sys
import threading
from types import SimpleNamespace

import pytest

from voice_broker import dashboard, desktop, desktop_ipc as ipc, desktop_policy as policy, sealed
from voice_broker.audit import Audit
from voice_broker.core import Broker
from voice_broker.notify import NtfyNotifier, send_link
from voice_broker.problems import Problem
from voice_broker.store import Store
from voice_broker.workers import managed_sessions as sessions

TOKEN = "tk_made-up-for-tests"


class PretendWindows:
    account = 7

    def __call__(self, function, data):
        if function == "CryptProtectData":
            return bytes([self.account]) + bytes(b ^ self.account for b in data)
        if data[:1] != bytes([self.account]):
            raise sealed.Unreadable("not this account")
        return bytes(b ^ self.account for b in data[1:])


@pytest.fixture(params=["pretend", pytest.param("real", marks=pytest.mark.skipif(os.name != "nt", reason="needs Windows"))])
def windows(request, monkeypatch):
    if request.param == "real":
        assert sealed.ENCRYPTS
        return None
    pretend = PretendWindows()
    monkeypatch.setattr(sealed, "ENCRYPTS", True)
    monkeypatch.setattr(sealed, "_windows", pretend)
    return pretend


@pytest.fixture
def root(tmp_path, monkeypatch):
    """A profile that an earlier version set up, with a readable token."""
    for name in ("STATE", "REPO", "TOOLS", "OPTIONS"):
        monkeypatch.setattr(sessions, name, getattr(sessions, name))
    profile, repo = tmp_path.resolve() / "Voice Broker", tmp_path.resolve() / "project"
    desktop.initialize(profile)
    (repo / ".git").mkdir(parents=True)
    (profile / "desktop.json").write_text(json.dumps({
        "format": 1, "tools": {"git": sys.executable, "codex": sys.executable}, "workspace": repo.as_posix(), "path": [],
        "phone": {"approval": "https://phone.example.org", "ntfy": "https://notify.example.org", "topic": "sample"}}))
    (profile / "ntfy-token").write_text(TOKEN)
    return profile


@pytest.fixture
def start(root, monkeypatch):
    """The real start up to the point where it would wait for requests."""
    def run():
        seen = []
        monkeypatch.setattr(ipc, "serve", lambda root, broker, stop: seen.append(sealed.read(broker.notifier.token_file)))
        desktop.serve(root)
        return seen
    monkeypatch.setenv("PATH", os.environ["PATH"])          # the start puts the profile's in its place
    monkeypatch.setattr(desktop, "require_standard_user", lambda: None)
    monkeypatch.setattr(desktop, "listener_address", lambda address: ("127.0.0.1", 0))
    return run


def hidden(root):
    """Nothing in the folder has the token readable, also not as base64."""
    for path in root.rglob("*"):
        if path.is_file():
            raw = path.read_bytes()
            assert TOKEN.encode() not in raw and base64.b64encode(TOKEN.encode())[:20] not in raw, path.name
    return True


def test_an_existing_installation_is_encrypted_at_its_next_start_and_goes_on(root, windows, start):
    settings = (root / "desktop.json").read_bytes()
    assert start() == [TOKEN]
    first = (root / "ntfy-token").read_bytes()
    assert first.startswith(sealed.MARK.encode()) and hidden(root)
    assert start() == [TOKEN] and (root / "ntfy-token").read_bytes() == first       # once is enough
    assert (root / "desktop.json").read_bytes() == settings and not list(root.glob(".*.tmp"))


@pytest.mark.parametrize("raw", [TOKEN.encode() + b"\r\n", b"\xef\xbb\xbf" + TOKEN.encode()])
def test_a_token_saved_by_hand_is_taken_as_an_editor_writes_it(root, windows, start, raw):
    (root / "ntfy-token").write_bytes(raw)
    assert start() == [TOKEN] and hidden(root)


def test_a_file_that_is_being_read_is_only_a_matter_of_patience(root, windows, start, monkeypatch):
    replace, tries = Path.replace, []

    def busy(old, new):
        if new.name == "ntfy-token":
            tries.append(new)
            if len(tries) < 3:
                raise PermissionError
        return replace(old, new)
    monkeypatch.setattr(Path, "replace", busy)
    assert start() == [TOKEN] and len(tries) == 3 and hidden(root)


def test_a_token_that_is_saved_between_two_tries_is_the_one_that_stays(root, windows, monkeypatch):
    replace, tries = Path.replace, []

    def busy(old, new):
        tries.append(new)
        if len(tries) == 1:
            new.write_text("tk_a-newer-one")
            raise PermissionError
        return replace(old, new)
    monkeypatch.setattr(Path, "replace", busy)
    assert sealed.renew(root / "ntfy-token") and sealed.read(root / "ntfy-token") == "tk_a-newer-one"
    assert sealed.state(root / "ntfy-token") == "encrypted"


@pytest.mark.parametrize("fails", ["encrypting", "writing"])
def test_what_cannot_be_encrypted_now_keeps_working(root, windows, start, monkeypatch, fails):
    def refuse(*args):
        raise OSError("private detail")
    if fails == "encrypting":
        monkeypatch.setattr(sealed, "_windows", refuse)
    else:
        monkeypatch.setattr(sealed.workflow, "write_private", refuse)
    assert start() == [TOKEN] and (root / "ntfy-token").read_text() == TOKEN
    said = (root / desktop.LOG).read_text()
    assert "couldn't encrypt the access token" in said and TOKEN not in said and "private detail" not in said


def test_a_write_that_breaks_off_leaves_the_old_file(root, windows, monkeypatch):
    def refuse(*args):
        raise OSError
    monkeypatch.setattr(Path, "replace", refuse)
    assert sealed.renew(root / "ntfy-token") is False
    assert (root / "ntfy-token").read_text() == TOKEN and not list(root.glob(".*.tmp"))


@pytest.mark.parametrize("raw", [b"", b" \n", TOKEN.encode("utf-16"), b"private-one\nprivate-two", "privät".encode(), sealed.MARK.encode() + b"no base64!",
                                 sealed.MARK.encode() + base64.b64encode(b"from another account")])
def test_a_token_that_cannot_be_read_stops_the_start_with_words(root, windows, start, raw):
    (root / "ntfy-token").write_bytes(raw)
    with pytest.raises(Problem, match="can't be read any more") as caught:
        start()
    assert (root / "ntfy-token").read_bytes() == raw        # nothing of it is lost
    said = (root / desktop.LOG).read_text() + json.dumps(caught.value.page())
    assert "ntfy-token" in said and "Traceback" not in said and "base64!" not in said and "priv" not in said
    with ipc.owner(root):
        pass                                                # and nobody holds the lock


def test_another_account_cannot_open_it(root, monkeypatch):
    pretend = PretendWindows()
    monkeypatch.setattr(sealed, "ENCRYPTS", True)
    monkeypatch.setattr(sealed, "_windows", pretend)
    assert sealed.renew(root / "ntfy-token")
    pretend.account = 8
    with pytest.raises(sealed.Unreadable):
        sealed.read(root / "ntfy-token")


def test_other_systems_keep_it_as_it_was(root, monkeypatch, start):
    monkeypatch.setattr(sealed, "ENCRYPTS", False)
    assert sealed.closed(TOKEN) == TOKEN and start() == [TOKEN] and (root / "ntfy-token").read_text() == TOKEN
    monkeypatch.setattr(ipc, "serve", lambda root, broker, stop: None)
    for raw in ("", sealed.MARK + "AAAA"):                  # no reason to refuse the start there, as before
        (root / "ntfy-token").write_text(raw)
        desktop.serve(root)
        assert (root / "ntfy-token").read_text() == raw
        with pytest.raises(sealed.Unreadable):
            sealed.read(root / "ntfy-token")


@pytest.mark.parametrize("raw", ["private-one\nprivate-two", "private\x01", ""])
def test_a_token_that_cannot_be_sent_counts_as_not_sent_and_is_never_quoted(root, raw):
    """The broker, the service and voice-passkey all handle an OSError. What Python says about such a header has it in full."""
    (root / "ntfy-token").write_text(raw)
    phone = NtfyNotifier("http://127.0.0.1:9", "sample", root / "ntfy-token", "https://phone.example.org")
    broker = Broker(lambda: policy.load(root), Store(root / "broker.db"), policy.DesktopRunner(), phone,
                    Audit(root / "audit.jsonl"), root / "STOP")
    answer = broker.request(dict(kind="action", target="desktop.check"), "test")
    assert answer["state"] == "failed"
    assert "private" not in json.dumps(answer) + (root / "audit.jsonl").read_text()
    with pytest.raises(sealed.Unreadable) as caught:
        send_link(phone, "link", "text", "Open", "https://phone.example.org")
    assert "private" not in str(caught.value) and caught.value.__cause__ is None


def test_the_setup_saves_it_encrypted_or_saves_nothing(root, windows, monkeypatch):
    repo = root.parent / "project"
    (root / "desktop.json").write_text(desktop.EMPTY_PROFILE)
    (root / "ntfy-token").unlink()
    monkeypatch.setattr(desktop, "require_standard_user", lambda: None)
    given = SimpleNamespace(ntfy="https://notify.example.org", approval="https://phone.example.org", topic="sample",
                            agent=["codex"], workspace=repo)
    tools = {"git": sys.executable, "codex": sys.executable}

    def refuse(*args):
        raise OSError
    with monkeypatch.context() as broken:
        broken.setattr(sealed, "_windows", refuse)
        with pytest.raises(Problem, match="couldn't encrypt") as caught:
            desktop.configure(root, given, token=TOKEN, tools=tools)
    assert caught.value.kept == "Nothing was saved."
    assert (root / "desktop.json").read_text() == desktop.EMPTY_PROFILE and not (root / "ntfy-token").exists()
    desktop.configure(root, given, token=TOKEN, tools=tools)
    assert hidden(root) and sealed.read(policy.load(root).ntfy_token_file) == TOKEN


def test_the_server_gets_the_real_token(root, windows):
    came = []

    class Ntfy(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            came.append(self.headers["Authorization"])
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass
    server = HTTPServer(("127.0.0.1", 0), Ntfy)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        phone = NtfyNotifier(f"http://127.0.0.1:{server.server_port}", "sample", root / "ntfy-token", "https://phone.example.org")
        phone.notice("before", "readable")
        assert sealed.renew(root / "ntfy-token") and hidden(root)
        phone.notice("after", "encrypted")
        send_link(phone, "link", "encrypted", "Open", "https://phone.example.org")
        assert came == ["Bearer " + TOKEN] * 3
        (root / "ntfy-token").write_text(sealed.MARK + "damaged")
        with pytest.raises(OSError):                        # what the broker already treats as "not sent"
            phone.notice("never", "sent")
        assert len(came) == 3
    finally:
        server.shutdown()
        server.server_close()


def test_the_page_says_how_it_really_is(root, windows):
    panel = dashboard.Panel(root)
    assert panel.act(dict(op="where"))["token"] == "readable"
    desktop.protect_token(policy.load(root), io.StringIO())
    assert panel.act(dict(op="where"))["token"] == "encrypted"
    (root / "ntfy-token").write_text(sealed.MARK + "damaged!")
    assert panel.act(dict(op="where"))["token"] == "unreadable"
    (root / "ntfy-token").unlink()
    assert panel.act(dict(op="where"))["token"] == "missing"


@pytest.mark.skipif(os.name != "nt", reason="needs Windows")
def test_windows_itself_refuses_a_changed_file(root):
    assert sealed.renew(root / "ntfy-token")
    raw = bytearray(base64.b64decode((root / "ntfy-token").read_text()[len(sealed.MARK):]))
    raw[-1] ^= 1
    (root / "ntfy-token").write_text(sealed.MARK + base64.b64encode(raw).decode())
    with pytest.raises(sealed.Unreadable):
        sealed.read(root / "ntfy-token")
