"""Public desktop acceptance checks. No external servers, logins or provider calls."""
from contextlib import closing, nullcontext
import http.client
import json
import os
from pathlib import Path
import sys
import threading
import time
import urllib.error

import pytest

from voice_broker import core, dashboard, desktop, desktop_ipc, desktop_policy, preview, workflow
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
    with pytest.raises(ValueError, match="another window"):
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
    assert (panel.root / "ntfy-token").read_text() == "dummy-test-only"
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
    with pytest.raises(ValueError, match="hermes"):  # switched on and missing: say so
        desktop_policy.load(panel.root)
    off = panel.act(dict(op="save", prefs=dict(data["prefs"], hermes=False), revision=data["revision"]))
    actions = desktop_policy.load(panel.root).actions
    assert "worker.codex_sessions" in actions and "worker.hermes_sessions" not in actions
    assert "hermes" not in sessions.TOOLS
    with pytest.raises(ValueError, match="hermes"):  # and it cannot be switched on while it is missing
        panel.act(dict(op="save", prefs=dict(off["prefs"], hermes=True), revision=off["revision"]))
    programs["codex"].unlink()
    with pytest.raises(ValueError, match="codex"):
        desktop_policy.load(panel.root)


def test_the_privacy_page_says_what_the_switch_does_not_clear():
    script = (dashboard.UI / "app.js").read_text(encoding="utf-8")
    assert "Audit file:" in script and "never cleared by these settings" in script
