"""Public desktop acceptance checks. No external servers, logins or provider calls."""
from contextlib import closing, contextmanager, nullcontext
import http.client
import json
import os
from pathlib import Path
import sqlite3
import sys
import threading
import time
import urllib.error

import pytest

from voice_broker import core, dashboard, desktop, desktop_ipc, desktop_policy, preview, sealed, workflow
from voice_broker.workers import managed_sessions as sessions


@pytest.fixture
def panel(tmp_path, monkeypatch):
    for k in ("OPTIONS", "STATE", "REPO", "TOOLS"):
        monkeypatch.setattr(sessions, k, getattr(sessions, k))
    root = tmp_path.resolve() / "App Support" / "Private"
    desktop.initialize(root)
    return dashboard.Panel(root)


def test_portable(panel):
    before = dict(workflow.DEFAULTS, ceiling=10, namesOnly=True, note="do not share",
                  memory="ask", hermesModel="private", codex=False, history="clear-on-end")
    workflow.save_private(panel.root / "workflow.json", before)
    run = lambda op, **args: panel.act(dict(op=op, **args))
    with pytest.raises(ValueError, match="No previous"):
        run("previous")
    doc = run("export")
    assert set(doc["preferences"]) == set(workflow.PORTABLE)
    assert "private" not in json.dumps(doc) and "do not share" not in json.dumps(doc)
    doc["preferences"].update(window=120, speech="detailed")
    raw = json.dumps(doc)
    checked = run("preview", text=raw)
    assert checked["changes"] == {"window": 120, "speech": "detailed"}
    assert workflow.load(panel.root) == before
    with desktop_ipc.owner(panel.root), pytest.raises(RuntimeError):
        run("apply", text=raw, revision=checked["revision"])
    after = run("apply", text=raw, revision=checked["revision"])
    assert after["prefs"] == dict(before, window=120, speech="detailed")
    assert "named window of 10 minutes" in workflow.instructions(after["prefs"])
    assert "do not share" not in run("previous")["text"]
    with pytest.raises(ValueError, match="another open"):
        run("apply", text=raw, revision=checked["revision"])
    run("apply", text=run("previous")["text"], revision=after["revision"])
    assert workflow.load(panel.root) == before
    if os.name != "nt":
        assert (panel.root / "workflow.json").stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("change", [{"codex": True}, {"token": "x"}, {"window": True},
                                    {"clarify": 1}, {"note": "inject"}, {"speech": "say anything"},
                                    {"priority": 2.0}, {"renew": "auto"}, {"appearance": ["light"]}])
def test_untrusted_import(change):
    doc = workflow.export(workflow.DEFAULTS)
    doc["preferences"].update(change)
    with pytest.raises(ValueError):
        workflow.preview(json.dumps(doc), workflow.DEFAULTS)


def test_malformed():
    good = json.dumps(workflow.export(workflow.DEFAULTS))
    for raw in ["{}", "[]", " " * 8193, '{"format":"v2",' + good[1:], good.replace("/v1", "/v2"),
                good.replace('"clock": "local",', ""), good.replace('"window": 60', '"window": NaN')]:
        with pytest.raises(ValueError):
            workflow.preview(raw, workflow.DEFAULTS)
    for k, v in [("quiet", "25:01-08:00"), ("effort", "other"), ("codexModel", "--bad"),
                 ("hermesModel", "file/path"), ("retention", -1), ("note", "abc\x00")]:
        with pytest.raises(ValueError):
            workflow.validate({**workflow.DEFAULTS, k: v})


def test_settings_listener(panel):
    with dashboard.listener(panel) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            host, port = server.server_address
            assert host == "127.0.0.1"
            headers = {"Origin": f"http://{host}:{port}", "Content-Type": "application/json",
                       "X-Voice-Session": panel.key}

            def post(payload='{"op":"state"}', **overrides):
                with closing(http.client.HTTPConnection(host, port, timeout=4)) as conn:
                    conn.request("POST", "/api", payload, {**headers, **overrides})
                    resp = conn.getresponse()
                    assert "frame-ancestors 'none'" in resp.getheader("Content-Security-Policy")
                    assert not resp.getheader("Access-Control-Allow-Origin")
                    assert resp.getheader("Cache-Control") == "no-store"
                    return resp.status, resp.read().decode()

            # Repeated rejections catch Windows closing the socket with the
            # request body unread. Invalid JSON must never be parsed before auth.
            for _ in range(8):
                for key, value in [("Host", "other.invalid"), ("Origin", "null"),
                                   ("Origin", "https://other.invalid"), ("Content-Type", "text/plain"),
                                   ("X-Voice-Session", "fake")]:
                    assert post(**{key: value})[0] == 403
            assert post("bad json", **{"X-Voice-Session": "invalid"})[0] == 403
            assert post("", **{"Transfer-Encoding": "chunked"})[0] == 400
            assert post('{"op":"state","op":"start"}')[0] == 400
            assert post('{"op":"approve"}')[0] == 400
            assert post(" " * 33000)[0] == 413
            code, data = post()
            assert code == 200 and panel.key not in data and json.loads(data)["prefs"] == workflow.DEFAULTS
            panel.deadline = 0
            assert post()[0] == 403
        finally:
            server.shutdown()
            thread.join(3)


@pytest.mark.parametrize("status", [200, 302, 401, 403, 404, 500])
def test_topic_must_be_private(monkeypatch, status):
    calls = []

    class MockNtfy:
        def open(self, request, timeout):
            calls.append(request)
            if isinstance(request, str) and status != 200:
                raise urllib.error.HTTPError(request, status, "", {}, None)
            return nullcontext(self)

    MockNtfy.status = 200
    monkeypatch.setattr(dashboard.urllib.request, "build_opener", lambda handler: MockNtfy())
    address = "https://notify.example.org/test-channel"
    if status in (401, 403):
        dashboard.send_code(address, "fake", "123456")
        assert calls[1].full_url == "https://notify.example.org"
        assert calls[1].headers["Authorization"] == "Bearer fake"
        assert "123456" in json.loads(calls[1].data)["message"]
        assert "fake" not in calls[0]
    else:
        with pytest.raises(ValueError):
            dashboard.send_code(address, "fake", "123456")
        assert len(calls) == 1


def prepare(panel, monkeypatch, discover=lambda name: sys.executable):
    repo = panel.root.parent / "Sample"
    repo.mkdir()
    (repo / ".git").mkdir()
    monkeypatch.setattr(desktop, "require_standard_user", lambda: None)
    monkeypatch.setattr(desktop_policy, "discover", discover)
    body = dict(op="send", workspace=str(repo), agents=["codex", "hermes"],
                ntfy="https://notify.example.org", approval="https://phone.example.org",
                topic="restricted", token="dummy-test-only")
    sent = []
    monkeypatch.setattr(dashboard, "send_code", lambda *args: sent.append(args))
    qr = panel.act({**body, "op": "qr"})
    assert qr["url"] == body["ntfy"] + "/restricted" and qr["image"].startswith("data:image/png")
    assert body["token"] not in json.dumps(qr)
    waiting = panel.act(body)
    assert waiting == dict(revision=panel.pending.revision, agents=["codex", "hermes"], workspace=str(repo),
                           ntfy=body["ntfy"], topic="restricted", approval=body["approval"],
                           programs={n: discover(n) for n in ("codex", "hermes", "git")})
    assert panel.act(dict(op="state"))["pending"] == waiting  # a reloaded page shows the same setup
    assert not (panel.root / "ntfy-token").exists()
    assert sent[0][1] == body["token"]
    return dict(op="pair", code=sent[0][2], revision=waiting["revision"])


def test_code_expiry(panel, monkeypatch):
    confirm = prepare(panel, monkeypatch)
    panel.pending.expires = time.monotonic() - 1
    with pytest.raises(ValueError):
        panel.act(confirm)
    assert panel.pending is None


def test_code_attempt_limit(panel, monkeypatch):
    confirm = prepare(panel, monkeypatch)
    for attempt in range(5):
        with pytest.raises(ValueError):
            panel.act({**confirm, "code": "wrong"})
    with pytest.raises(ValueError):
        panel.act(confirm)
    assert not (panel.root / "ntfy-token").exists()


def test_pair_and_enforce(panel, monkeypatch):
    confirm = prepare(panel, monkeypatch)
    data = panel.act(confirm)
    assert data["agents"] == ["codex", "hermes"]
    assert "dummy-test-only" not in json.dumps(data)
    assert sealed.read(panel.root / "ntfy-token") == "dummy-test-only"
    assert ("dummy-test-only" in (panel.root / "ntfy-token").read_text()) == (os.name != "nt")
    if os.name != "nt":
        assert (panel.root / "ntfy-token").stat().st_mode & 0o077 == 0
    with pytest.raises(ValueError):
        panel.act(confirm)
    prefs = dict(data["prefs"], namesOnly=True, ceiling=15, expiry=3, limit=10,
                 quiet="23:00-07:00", history="clear-on-end", hermes=False, codexModel="model-x",
                 effort="high", priority=3, combine=False, note="local instructions")
    panel.act(dict(op="save", prefs=prefs, revision=data["revision"]))
    cfg = desktop_policy.load(panel.root)
    assert cfg.approval_seconds == 180 and cfg.max_per_hour == 10
    assert cfg.escalation.quiet == (1380, 420) and not cfg.nudge.combine_waiting
    assert cfg.in_window_priority == 3 and "worker.hermes_sessions" not in cfg.actions
    assert cfg.actions["desktop.check"].tier == "B" and cfg.actions["desktop.verify"].tier == "C"
    assert "desktop.check" not in cfg.actions["worker.window"].window
    for minutes, name in [(10, "all"), (20, "docs")]:
        with pytest.raises(core.RequestError):
            core.build_plan(cfg, dict(kind="action", target="worker.window",
                                     command=core.params_command(dict(minutes=str(minutes), sessions=name))))
    command = sessions.codex_command("-", data["workspace"])
    assert "model-x" in command and 'model_reasoning_effort="high"' in command
    assert "note" not in sessions.OPTIONS
    monkeypatch.setattr(sessions, "launch", lambda turn: None)
    with closing(sessions.database()) as db:
        def run(*args):
            return sessions.dispatch(db, args, lambda p: sessions.validate_folder(p, None))
        run("codex-start", data["workspace"], "docs", "update docs")
        target = run("codex-resolve", "docs", "end")
        turn = db.execute("SELECT turn FROM sessions").fetchone()[0]
        run("codex-end", target)
        sessions.worker(db, turn)  # it was asked to end before its worker came
        assert not db.execute("SELECT 1 FROM sessions").fetchone()
        assert not db.execute("SELECT 1 FROM history").fetchone()
    workflow.save_private(panel.root / "workflow.json", dict(prefs, ceiling=0))
    assert "worker.window" not in desktop_policy.load(panel.root).actions


def test_preview_is_standalone(panel):
    html = preview.build()
    assert "window.previewData=" in html and "default-src 'none'" in html
    assert str(panel.root) not in html and str(Path.home()) not in html
    assert '<script src=' not in html and 'href="/style.css"' not in html


def test_a_confirmation_only_counts_for_the_setup_that_was_shown(panel, monkeypatch):
    """0.1.0a6 showed the form (checkout B) and saved what the code was requested for (checkout A)."""
    first = prepare(panel, monkeypatch)
    other = panel.root.parent / "Other"
    (other / ".git").mkdir(parents=True)
    panel.next_send = 0
    sent = []
    monkeypatch.setattr(dashboard, "send_code", lambda *args: sent.append(args))
    shown = panel.act(dict(op="send", workspace=str(other), agents=["codex"], ntfy="https://notify.example.org",
                           approval="https://phone.example.org", topic="restricted", token="dummy-test-only"))
    assert shown["workspace"] == str(other) and shown["revision"] != first["revision"]
    code = sent[0][2]
    for stale in (dict(op="pair", code=code), {**first, "code": code}):
        with pytest.raises(ValueError, match="changed or replaced"):
            panel.act(stale)
    assert not (panel.root / "ntfy-token").exists()
    saved = panel.act(dict(op="pair", code=code, revision=shown["revision"]))
    assert saved["workspace"] == other.as_posix() and saved["agents"] == ["codex"] and saved["pending"] is None


def test_cancelling_forgets_the_setup(panel, monkeypatch):
    confirm = prepare(panel, monkeypatch)
    panel.act(dict(op="cancel"))
    assert panel.act(dict(op="state"))["pending"] is None
    with pytest.raises(ValueError, match="new code"):
        panel.act(confirm)


def test_an_older_page_cannot_cancel_a_newer_setup(panel, monkeypatch):
    confirm = prepare(panel, monkeypatch)
    for older in ("0" * 32, ""):                # its own code was replaced, or it knows of none
        panel.act(dict(op="cancel", revision=older))
        assert panel.act(dict(op="state"))["pending"]["revision"] == confirm["revision"]
    panel.act(dict(op="cancel", revision=confirm["revision"]))
    assert panel.act(dict(op="state"))["pending"] is None


@pytest.mark.skipif(os.name == "nt", reason="Windows wants .exe files")
def test_a_switched_off_agent_may_be_missing(panel, monkeypatch, tmp_path):
    programs = {name: tmp_path / name for name in ("git", "codex", "hermes")}
    for path in programs.values():
        path.write_text("#!/bin/sh\n")
        path.chmod(0o700)
    confirm = prepare(panel, monkeypatch, discover=lambda name: str(programs[name].resolve()))
    # A program that turns up elsewhere after the page was shown is not the one that was confirmed.
    monkeypatch.setattr(desktop_policy, "discover", lambda name: "/somewhere/else/" + name)
    data = panel.act(confirm)
    assert json.loads((panel.root / "desktop.json").read_text())["tools"] == {n: str(p) for n, p in programs.items()}
    programs["hermes"].unlink()
    assert panel.act(dict(op="state"))["missing"] == ["hermes"]
    with pytest.raises(ValueError, match="Hermes"):  # switched on and missing: say so
        desktop_policy.load(panel.root)
    off = panel.act(dict(op="save", prefs=dict(data["prefs"], hermes=False), revision=data["revision"]))
    actions = desktop_policy.load(panel.root).actions
    assert "worker.codex_sessions" in actions and "worker.hermes_sessions" not in actions
    assert "hermes" not in sessions.TOOLS
    with pytest.raises(ValueError, match="Hermes"):  # and it cannot be switched on while it is missing
        panel.act(dict(op="save", prefs=dict(off["prefs"], hermes=True), revision=off["revision"]))
    programs["codex"].unlink()
    with pytest.raises(ValueError, match="Codex"):
        desktop_policy.load(panel.root)


def test_the_privacy_page_says_what_the_switch_does_not_clear():
    script = "".join((dashboard.UI / name).read_text(encoding="utf-8") for name in ("words.js", "app.js"))
    assert 'audit: ["Audit file"' in script and "never cleared by these settings" in script


def test_every_setting_has_words():
    """The page explains each setting in one line, and a setting that opens something up says so."""
    words = (dashboard.UI / "words.js").read_text(encoding="utf-8")
    block = words[words.index("const WORDS = {"):words.index("const GUIDANCE")]
    for name in workflow.FIELDS:
        entry = block[block.index(f"\n  {name}: {{"):]
        entry = entry[:entry.index("\n  }", 1)] if not entry.split("\n")[1].endswith("},") else entry.split("\n")[1]
        assert "name:" in entry and "line:" in entry, name
    assert "risk:" in block and "Never put a password here" in block


def error_of(panel, **body):
    with pytest.raises(ValueError) as caught:
        panel.act(body)
    return dashboard.explained(caught.value).page()


def test_the_folder_errors_say_what_to_do(panel, tmp_path):
    plain = tmp_path.resolve() / "plain"
    plain.mkdir()
    for given, what in (("", "needs a project folder"), ("sample", "full path"), (str(plain / "none"), "no folder"),
                        (str(plain), "doesn't use Git"), (str(panel.root), "own settings")):
        found = error_of(panel, op="check", part="folder", workspace=given)
        assert what in found["what"] and found["do"] and found["field"] == "workspace"


@pytest.mark.parametrize("error,field,what", [
    (urllib.error.URLError(ConnectionRefusedError()), "ntfy", "can't be reached"), (TimeoutError(), "ntfy", "too long"),
    (urllib.error.HTTPError("x", 404, "", {}, None), "ntfy", "doesn't look like"),
    (urllib.error.HTTPError("x", 503, "", {}, None), "ntfy", "problem of its own")])
def test_a_server_that_fails_is_named_without_private_details(monkeypatch, error, field, what):
    class Server:
        def open(self, request, timeout):
            raise error
    monkeypatch.setattr(dashboard.urllib.request, "build_opener", lambda handler: Server())
    with pytest.raises(dashboard.Problem) as caught:
        dashboard.send_code("https://notify.example.org/secret-topic", "tk_secret", "123456")
    found = caught.value.page()
    assert found["field"] == field and what in found["what"] and "nothing was saved" in found["kept"]
    assert not any(private in json.dumps(found) for private in ("notify.example.org", "secret-topic", "tk_secret", "123456"))


def test_an_unexpected_error_shows_only_its_kind():
    found = dashboard.explained(OSError("/private/place and a token")).page()
    assert found["detail"] == "OSError" and "/private" not in json.dumps(found)


def test_a_place_can_only_be_named(panel, monkeypatch):
    opened = []
    monkeypatch.setattr(dashboard.subprocess, "Popen", lambda command, **_: opened.append(command[-1]))
    monkeypatch.setattr(dashboard.autostart, "state", lambda root: "off")
    monkeypatch.setattr(dashboard.os, "startfile", opened.append, raising=False)
    shown = panel.act(dict(op="where"))
    assert {p["id"] for p in shown["places"]} == {"settings", "requests", "audit", "sessions", "log", "program"}
    panel.act(dict(op="reveal", place="log"))
    assert [str(p) for p in opened] == [str(panel.root)]
    for wrong in ("/etc", "../..", "", str(panel.root)):
        with pytest.raises(ValueError):
            panel.act(dict(op="reveal", place=wrong))
    assert len(opened) == 1
    with pytest.raises(ValueError):
        panel.act(dict(op="reveal", place="workspace"))             # none is set up yet
    folder = panel.root.parent / "project"
    folder.mkdir()
    (panel.root / "desktop.json").write_text(json.dumps(dict(format=1, workspace=str(folder))))
    panel.act(dict(op="reveal", place="workspace"))
    assert str(opened[-1]) == str(folder)


class Gone:
    """A broker that says something in its log and ends."""
    returncode = 1

    def __init__(self, command, **_):
        with pytest.raises(ValueError), desktop.logged(Path(command[command.index("--profile") + 1])):
            raise dashboard.Problem("Port 8790 is taken.", "Close the other program.", kept="")

    def poll(self):
        return 1


def test_a_start_that_fails_says_why(panel, monkeypatch):
    (panel.root / desktop.LOG).write_text("Voice Broker ready.\n" * 5000)          # of an earlier run
    (panel.root / desktop.LOG).chmod(0o600)
    monkeypatch.setattr(dashboard.subprocess, "Popen", Gone)
    found = error_of(panel, op="start")
    assert found["do"] == "Close the other program." and found["action"] == "log"
    text = panel.act(dict(op="log"))["text"]
    assert text.startswith("Started 20") and "ready" not in text
    (panel.root / desktop.LOG).write_text("x" * 90000)
    assert len(panel.act(dict(op="log"))["text"]) == dashboard.LOG_SHOWN
    if os.name != "nt":
        assert (panel.root / desktop.LOG).stat().st_mode & 0o077 == 0


class Broker:
    """Holds the lock like the real one, and lets go a moment after it is asked to stop."""

    def __init__(self, root, obeys=True):
        self.root, self.held, self.gone, self.release = root, threading.Event(), threading.Event(), threading.Event()
        self.obeys = obeys
        self.thread = threading.Thread(target=self.run)
        self.thread.start()
        assert self.held.wait(5)

    def run(self):
        with desktop_ipc.owner(self.root):
            self.held.set()
            while not self.release.is_set() and not (self.obeys and desktop_ipc.Off(self.root).exists()):
                time.sleep(.01)
            time.sleep(.2)
            self.gone.set()


@pytest.fixture
def brokers(panel, monkeypatch):
    """Starting one from the page starts a pretend one."""
    made = []

    def start(root, seen="", resume=False):
        with desktop_ipc.owner(root):
            if (root / "STOP").exists() and (resume or not desktop_ipc.Off(root).lift(seen)):
                return
        made.append(Broker(root))
    monkeypatch.setattr(dashboard, "start", start)
    start(panel.root)
    yield made
    for broker in made:
        broker.release.set()
        broker.thread.join(5)


def save(panel, **change):
    prefs = workflow.load(panel.root)
    return panel.act(dict(op="save", prefs=dict(prefs, **change), revision=dashboard.revision(prefs), restart=True))


def test_stop_answers_when_the_broker_is_gone(panel, brokers):
    panel.act(dict(op="stop"))
    assert brokers[0].gone.is_set() and (panel.root / "STOP").exists()


def test_stop_says_when_the_broker_is_still_there(panel, monkeypatch):
    monkeypatch.setattr(dashboard, "STOP_SECONDS", .2)
    broker = Broker(panel.root, obeys=False)
    try:
        assert error_of(panel, op="stop")["what"] == "Voice Broker hasn't stopped yet."
        now = dashboard.status(panel.root)
        assert now["stopping"] and not now["stopped"] and not now["online"]
    finally:
        broker.release.set()
        broker.thread.join(5)


def test_saving_pauses_a_running_broker(panel, brokers):
    assert save(panel, window=10)["prefs"]["window"] == 10
    assert len(brokers) == 2 and brokers[0].gone.is_set() and not brokers[1].gone.is_set()
    prefs = workflow.load(panel.root)
    with pytest.raises(desktop_ipc.Running):            # nobody agreed to a pause
        panel.act(dict(op="save", prefs=dict(prefs, window=30), revision=dashboard.revision(prefs)))
    assert workflow.load(panel.root) == prefs and len(brokers) == 2


def test_everything_is_checked_before_anything_is_stopped(panel, brokers):
    good = workflow.load(panel.root)
    was = dashboard.revision(good)
    for change, revision, field in ((dict(quiet="22:00-"), was, "quiet"), (dict(codexModel="a model"), was, "codexModel"),
                                    (dict(window=10), "an older one", "")):
        found = error_of(panel, op="save", prefs=dict(good, **change), revision=revision, restart=True)
        assert found["field"] == field
    settings = json.loads((panel.root / "desktop.json").read_bytes())
    (panel.root / "desktop.json").write_text(json.dumps(dict(settings, tools={"git": sys.executable, "codex": "/gone/codex"})))
    workflow.save_private(panel.root / "workflow.json", dict(good, codex=False))
    off = workflow.load(panel.root)
    assert error_of(panel, op="save", prefs=dict(off, codex=True), revision=dashboard.revision(off), restart=True)["field"] == "agents"
    assert len(brokers) == 1 and not brokers[0].gone.is_set() and not desktop_ipc.Off(panel.root).exists()


def test_a_program_that_is_gone_keeps_the_broker_running(panel, brokers):
    """It was switched on all along, so no single change would show it."""
    folder = panel.root.parent / "project"
    (folder / ".git").mkdir(parents=True)
    (panel.root / "ntfy-token").write_text("x")
    (panel.root / "desktop.json").write_text(json.dumps(dict(
        format=1, workspace=folder.as_posix(), tools={"git": sys.executable, "codex": "/gone/codex"},
        phone=dict(approval="https://phone.example.org", ntfy="https://notify.example.org", topic="sample"))))
    before = workflow.load(panel.root)
    with pytest.raises(ValueError):
        save(panel, window=10)
    assert workflow.load(panel.root) == before and len(brokers) == 1 and not brokers[0].gone.is_set()


@pytest.mark.parametrize("moment", ["before the pause", "while writing", "after the pause", "while it starts"])
def test_a_stop_during_a_restart_counts(panel, brokers, monkeypatch, moment):
    """The owner stops it on another page. Whenever that is, it stays off, and the change is saved or refused."""
    owner_stops = (panel.root / "STOP").touch
    paused, write, start = dashboard.paused, panel.write, dashboard.start

    @contextmanager
    def pausing(root):
        if moment == "before the pause":
            owner_stops()
        with paused(root):
            yield
        if moment == "after the pause":
            owner_stops()

    def writing(body):
        write(body)
        if moment == "while writing":
            owner_stops()

    def starting(root, **how):
        start(root, **how)
        if moment == "while it starts":
            owner_stops()
            brokers[-1].thread.join(5)
    monkeypatch.setattr(dashboard, "paused", pausing)
    monkeypatch.setattr(panel, "write", writing)
    monkeypatch.setattr(dashboard, "start", starting)
    assert save(panel, window=10)["stopped"]
    assert all(b.gone.is_set() for b in brokers) and workflow.load(panel.root)["window"] == 10
    assert (panel.root / "STOP").exists() and not (panel.root / "PAUSE").exists()


def test_the_real_start_leaves_a_stop_alone(panel, monkeypatch):
    begun = []

    class Child:
        returncode = 1

        def __init__(self, command, **_):
            begun.append(command)
            (panel.root / "STOP").touch()               # stopped again before it is up

        def poll(self):
            return 1
    monkeypatch.setattr(dashboard.subprocess, "Popen", Child)
    (panel.root / "STOP").touch()
    dashboard.start(panel.root, resume=True)
    assert not begun and (panel.root / "STOP").exists()
    now = panel.act(dict(op="start", seen=dashboard.status(panel.root)["stop"]))     # ends the old Stop, not the new one
    assert len(begun) == 1 and now["stopped"] and not now["online"] and not (panel.root / "STOP.ending").exists()


@pytest.mark.parametrize("moment", ["before", "while the settings are read", "while it is lifted"])
def test_starting_ends_only_the_stop_that_was_seen(panel, monkeypatch, moment):
    monkeypatch.setattr(dashboard.subprocess, "Popen", lambda *a, **k: pytest.fail("started"))
    stop, load, replace = panel.root / "STOP", dashboard.policy.load, os.replace
    later = [time.time_ns() + 10 ** 9]

    def stopped_again():
        stop.touch()
        os.utime(stop, ns=(later[0], later[0]))
        later[0] += 10 ** 9

    def loading(root):
        if moment == "while the settings are read":
            stopped_again()
        return load(root)

    def replacing(old, new):
        if moment == "while it is lifted" and Path(old) == stop:
            stopped_again()
        replace(old, new)
    monkeypatch.setattr(dashboard.policy, "load", loading)
    monkeypatch.setattr(desktop_ipc.os, "replace", replacing)
    for first in (False, True) if moment != "while it is lifted" else (True,):
        stop.unlink(missing_ok=True)
        if first:
            stop.touch()
        seen = dashboard.status(panel.root)["stop"]
        assert bool(seen) is first
        if moment == "before":
            stopped_again()
        found = error_of(panel, op="start", seen=seen)
        assert found["kept"] == "It stays off." and found["action"] == "refresh"
        assert dashboard.status(panel.root)["stopped"] and dashboard.status(panel.root)["stop"] != seen
    assert error_of(panel, op="start")["kept"] == "It stays off."       # a page that says nothing has seen nothing


def test_three_stops_in_a_row_and_nobody_can_end_the_last(panel, monkeypatch):
    """The first was on the page. The second comes before it is lifted, the third right after. The clock stands still."""
    off, replace, marks = desktop_ipc.Off(panel.root), os.replace, []

    def replacing(old, new):
        if Path(new) == off.stop:
            os.utime(old, (42, 42))
        replace(old, new)

    def stops():
        off.ask()
        marks.append(off.mark())

    def lifting(old, new):
        if Path(new).name == "STOP.ending":
            stops()
            replacing(old, new)
            stops()
        else:
            replacing(old, new)
    monkeypatch.setattr(desktop_ipc.os, "replace", replacing)
    stops()
    first = marks[0]
    monkeypatch.setattr(desktop_ipc.os, "replace", lifting)
    assert not off.lift(first)
    monkeypatch.setattr(desktop_ipc.os, "replace", replacing)
    last = off.mark()
    assert len({*marks, last}) == 4 and "" not in marks and len({mark.partition("-")[2] for mark in (*marks, last)}) == 1
    assert not any(off.lift(old) for old in marks) and off.mark() == last
    assert off.lift(last) and not list(panel.root.glob("STOP*"))


def test_a_stop_survives_a_full_disk_and_a_crash(panel, monkeypatch):
    """The first was on the page, a second one came, and then nothing more can be written."""
    off, replace = desktop_ipc.Off(panel.root), os.replace
    off.ask()
    first, ask = off.mark(), off.ask

    def full():
        raise OSError("disk full")

    def replacing(old, new):
        if Path(new) == off.ending:
            ask()
            monkeypatch.setattr(off, "ask", full)
        replace(old, new)
    monkeypatch.setattr(desktop_ipc.os, "replace", replacing)
    with pytest.raises(OSError):
        off.lift(first)
    monkeypatch.undo()
    assert not off.stop.exists() and off.exists() and off.mark() not in ("", first)
    now = dashboard.status(panel.root)
    assert now["stopped"] and now["stop"] == off.mark()
    with pytest.raises(dashboard.Problem):
        desktop.serve(panel.root)
    assert not off.lift(first) and off.lift(now["stop"]) and not off.exists() and not list(panel.root.glob("STOP*"))


def test_a_reader_on_windows_only_delays_the_end_of_a_stop(panel, monkeypatch):
    off, unlink, tries = desktop_ipc.Off(panel.root), os.unlink, []

    def busy(path):
        tries.append(path)
        if len(tries) < 3:
            raise PermissionError
        unlink(path)
    off.ask()
    monkeypatch.setattr(desktop_ipc.os, "unlink", busy)
    assert off.lift(off.mark()) and len(tries) == 3 and not off.exists()


def test_a_stop_made_by_hand_counts_too(panel):
    off = desktop_ipc.Off(panel.root)
    off.stop.touch()
    os.utime(off.stop, ns=(1, 1))
    first = off.mark()
    off.stop.touch()
    assert first and off.mark() != first and not off.lift(first) and off.lift(off.mark())


def test_asked_to_stop_is_never_shown_as_running(panel, monkeypatch):
    """The broker answered, and then the Stop came."""
    def answers(root, message, timeout=0):
        desktop_ipc.Off(root).ask()
        return {"windows": [{"sessions": [], "until": 1}], "since": 1}
    monkeypatch.setattr(dashboard.ipc, "call", answers)
    now = dashboard.status(panel.root)
    assert not now["online"] and now["stopped"] and not now["windows"] and now["since"] is None


def test_a_pause_that_takes_too_long_starts_and_saves_nothing(panel, brokers, monkeypatch):
    monkeypatch.setattr(dashboard, "STOP_SECONDS", .2)
    brokers[0].release.set()
    brokers[0].thread.join(5)
    brokers[0] = Broker(panel.root, obeys=False)
    before = workflow.load(panel.root)
    with pytest.raises(dashboard.Problem) as caught:
        save(panel, window=10)
    assert caught.value.kept == "Nothing was saved." and "not running" not in str(caught.value.page())
    assert workflow.load(panel.root) == before and len(brokers) == 1
    now = dashboard.status(panel.root)                  # it still works on something, so it isn't simply off
    assert now["stopping"] and not now["stopped"]
    brokers[0].release.set()
    brokers[0].thread.join(5)
    now = dashboard.status(panel.root)
    assert not now["stopping"] and not now["stopped"] and not now["online"]


def test_a_real_broker_ends_for_a_pause_and_clears_an_old_one(panel):
    (panel.root / "PAUSE").touch()                      # left over from a computer that went off
    ended = threading.Event()

    def run():
        desktop.serve(panel.root)
        ended.set()
    threading.Thread(target=run, daemon=True).start()
    for _ in range(100):
        if "windows" in desktop_ipc.call(panel.root, {"op": "snapshot"}, timeout=.4):
            break
        time.sleep(.1)
    assert not (panel.root / "PAUSE").exists() and not ended.is_set()
    with dashboard.paused(panel.root):
        assert ended.wait(5)
    assert "ready" in (panel.root / desktop.LOG).read_text()


def test_the_log_holds_no_traceback_and_nothing_a_library_says(panel, monkeypatch):
    monkeypatch.setattr(sys, "stderr", None)            # as at sign-in on Windows
    with pytest.raises(ValueError), desktop.logged(panel.root) as log, desktop.quiet(log):
        failing = threading.Thread(target=lambda: int("https://phone.example.org/secret"))
        failing.start()
        failing.join()
        print("192.0.2.7 disconnected", file=sys.stderr)
        raise ValueError("a path like /home/you/private")   # raised in this test, not by the program
    text = (panel.root / desktop.LOG).read_text()
    assert "failed: ValueError" in text and text.splitlines()[-1] == "ValueError" and sys.stderr is None
    assert not any(private in text for private in ("phone.example", "192.0.2.7", "/home/you", "Traceback", ".py"))
    assert dashboard.explained(ValueError("a path like /home/you/private")).detail == "ValueError"


def test_what_python_says_inside_our_own_code_is_not_ours():
    """The error comes from a line of the program, but its words hold what was read."""
    from voice_broker.workers import managed_sessions
    with pytest.raises(ValueError) as caught:
        managed_sessions.members("turn", "https://phone.example.org/secret|a|b")
    assert "phone.example" in str(caught.value)
    assert desktop.words(caught.value) == "ValueError" and "phone.example" not in str(dashboard.explained(caught.value).page())
    for name in ("desktop", "desktop_ipc", "desktop_policy", "workflow", "dashboard", "autostart"):
        source = (Path(dashboard.__file__).parent / f"{name}.py").read_text(encoding="utf-8")
        assert 'raise ValueError("' not in source and "raise RuntimeError(" not in source, name     # Said or Problem, or no words


def test_a_broker_that_is_being_stopped_is_not_restarted_by_saving(panel):
    broker = Broker(panel.root, obeys=False)
    (panel.root / "STOP").touch()
    try:
        with pytest.raises(desktop_ipc.Running):
            save(panel, window=10)
    finally:
        broker.release.set()
        broker.thread.join(5)
    assert (panel.root / "STOP").exists()


def test_saved_but_not_started_says_both(panel, brokers, monkeypatch):
    def fails(root, **how):
        raise dashboard.Problem("Voice Broker stopped right after starting.", "Port taken.", kept="Your settings are unchanged.")
    monkeypatch.setattr(dashboard, "start", fails)
    found = save(panel, window=10)
    assert found["prefs"]["window"] == 10 and found["trouble"]["kept"] == "Your new settings are saved." and found["trouble"]["action"] == "start"


def test_a_request_that_ran_out_of_time_is_not_waiting(panel):
    from voice_broker.store import Store
    Store(panel.root / "broker.db")
    with closing(sqlite3.connect(panel.root / "broker.db")) as db, db:
        columns = [row[1] for row in db.execute("PRAGMA table_info(approvals)")]
        for n, expires in enumerate((time.time() - 1, time.time() + 60)):
            row = dict(dict.fromkeys(columns, ""), id=str(n), state="pending", created=1, expires=expires, idem_key=str(n))
            db.execute(f"INSERT INTO approvals({','.join(columns)}) VALUES({','.join('?' * len(columns))})", [row[c] for c in columns])
    assert [r["state"] for r in dashboard.status(panel.root)["recent"]] == ["pending", "expired"]


def test_a_slow_answer_is_not_cut_off_and_a_slow_question_is(monkeypatch):
    from http.server import BaseHTTPRequestHandler
    from voice_broker import server as web
    monkeypatch.setattr(web, "HTTP_DEADLINE_SECONDS", .3)

    class Slow(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/allowed":
                self.server.allow(self.connection, 5)
            time.sleep(.8)
            try:
                self.send_response(200)
                self.end_headers()
            except OSError:
                pass
    with web.BoundedHTTPServer(("127.0.0.1", 0), Slow) as listening:
        threading.Thread(target=listening.serve_forever, daemon=True).start()
        for path, fine in (("/allowed", True), ("/other", False)):
            connection = http.client.HTTPConnection("127.0.0.1", listening.server_port, timeout=5)
            connection.request("GET", path)
            try:
                assert connection.getresponse().status == 200 and fine
            except (OSError, http.client.HTTPException):
                assert not fine
            connection.close()
        listening.shutdown()
