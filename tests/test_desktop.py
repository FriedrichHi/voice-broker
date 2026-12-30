"""Portable acceptance tests. No accounts, phone notifications, live agents or startup changes."""
import asyncio
from contextlib import closing, contextmanager
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import tomllib
from types import SimpleNamespace

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import pytest

from voice_broker import desktop, desktop_ipc as ipc, desktop_policy as policy
from voice_broker.audit import Audit
from voice_broker.core import Broker
from voice_broker.demo import Phone
from voice_broker.store import Store
from voice_broker.workers import managed_sessions as sessions, hermes_turn


@pytest.fixture
def root(tmp_path):
    profile = tmp_path.resolve() / "App Support" / "Voice Broker"
    desktop.initialize(profile)
    return profile


@pytest.fixture
def configured(root, monkeypatch):
    for name in ("STATE", "REPO", "TOOLS", "OPTIONS"):
        monkeypatch.setattr(sessions, name, getattr(sessions, name))
    repo = root.parent / "Project With Spaces"
    repo.mkdir()
    (repo / ".git").mkdir()
    data = {"format": 1, "tools": dict.fromkeys(["git", "codex", "hermes"], sys.executable),
            "workspace": repo.as_posix(), "path": [],
            "phone": {"approval": "https://phone.example.org", "ntfy": "https://notify.example.org",
                      "topic": "preview"}}
    (root / "desktop.json").write_text(json.dumps(data))
    (root / "ntfy-token").write_text("dummy-local-test")
    return policy.load(root)


def test_profile(root):
    desktop.check(root)
    with pytest.raises(FileExistsError):
        desktop.initialize(root)
    assert list(policy.load(root).actions) == ["desktop.status"]
    assert ipc.call(root, {"op": "catalogue"})["outcome"] == "unavailable"
    with ipc.owner(root):
        with pytest.raises(RuntimeError), ipc.owner(root):
            pytest.fail("Multiple brokers acquired the same profile")
    with ipc.owner(root):
        pass
    if os.name == "posix":
        root.chmod(0o755)
        with pytest.raises(ValueError):
            desktop.check(root)


def test_profile_refuses_linked_files(root):
    (root / "alias").hardlink_to(root / "desktop.json")
    with pytest.raises(ValueError):
        desktop.check(root)


@pytest.mark.parametrize("value", ["http://phone.example.org", "https://user@localhost",
                                  "https://phone.example.org/a", "https://phone.example.org#x",
                                  "https://phone.example.org?x", "https://phone.example.org:70000"])
def test_origin(value):
    with pytest.raises(ValueError):
        policy.origin(value)


def test_catalogue(configured):
    assert not configured.free and not configured.hosts
    assert configured.rp_id == "phone.example.org"
    window = configured.actions["worker.window"]
    assert len(window.window) == 6 and window.max_minutes == 120
    assert configured.actions["desktop.verify"].tier == "C"
    assert all(configured.actions[n].tier == "B" and "interrupt" not in n for n in window.window)
    assert policy.DesktopRunner().run(["echo", "arbitrary"], 1, 100).exit_code != 0
    table = policy.actions(["codex"], "C:/Users/worker/Project Files")
    assert not any("hermes" in key for key in table)
    assert table["worker.start_codex_session"]["argv"][1] == "C:/Users/worker/Project Files"


@pytest.mark.parametrize("agent", ["codex", "hermes"])
def test_real_dispatch_window(root, configured, monkeypatch, agent):
    launches = []
    monkeypatch.setattr(sessions, "launch", launches.append)
    phone = Phone()
    phone.window_notice = lambda *a, **k: None
    broker = Broker(lambda: configured, Store(root / "broker.db"), policy.DesktopRunner(), phone,
                    Audit(root / "audit.jsonl"), root / "STOP")
    def submit(action, **params):
        req = dict(kind="action", target="worker." + action)
        if params:
            req["params"] = params
        return broker.request(req, "test")
    def settled(result):
        return broker.wait_status(result["id"], 3)
    grant = submit("window", minutes="5", sessions="docs")
    assert grant["state"] == "pending"
    broker.decide(*phone.pending, "approve")
    assert settled(grant)["state"] == "done"
    start = f"start_{agent}_session"
    first = settled(submit(start, **{"name": "docs", "text": "read documentation"}))
    assert first["state"] == "done" and len(launches) == 1
    assert submit(start, **{"name": "outside", "text": "wait"})["state"] == "pending"
    assert len(launches) == 1
    with closing(sessions.database()) as db, db:
        db.execute("UPDATE sessions SET status='idle'")
    follow = settled(submit(f"message_{agent}_session", session="docs", text="read again"))
    assert follow["state"] == "done" and len(launches) == 2
    assert settled(submit(f"end_{agent}_session", session="docs"))["state"] == "done"
    assert submit("stop")["state"] == "done"
    assert submit(start, **{"name": "docs", "text": "after stop"})["state"] == "pending"


def test_real_hermes_files(tmp_path):
    repo = tmp_path.resolve()
    git = shutil.which("git")
    subprocess.run([git, "init", "-q", str(repo)], check=True)
    for name in ["guide.md", "secret.txt", "hidden.md"]:
        (repo / name).write_text("initial")
    subprocess.run([git, "-C", str(repo), "add", "guide.md", "secret.txt"], check=True)
    files = hermes_turn.Files(str(repo))
    assert files.tool({"list": ""}) == ["guide.md"]
    for name in ("../escape.md", "hidden.md", "secret.txt"):
        with pytest.raises(ValueError):
            files.tool({"read": name})
    assert files.tool({"read": "guide.md"}) == "initial"
    assert files.tool({"write": "guide.md", "text": "saved"}) == "saved"
    assert (repo / "guide.md").read_text() == "saved"
    with pytest.raises(ValueError):
        files.tool({"write": "guide.md", "text": "unseen"})


def test_client_config(root):
    text = desktop.client_config(root)
    parsed = tomllib.loads(text.split("\n\n")[0])["mcp_servers"]["voice-broker"]
    assert parsed["args"][-2:] == [str(root), "mcp"]
    assert "trust: untrusted" in text and "ntfy" not in text


def test_stale_mail_is_never_replayed(root):
    with closing(ipc.connect(root)) as db:
        db.executescript("CREATE TABLE calls(ticket TEXT, created REAL, body TEXT, answer TEXT);"
                         "CREATE TABLE heartbeat(stamp REAL);INSERT INTO heartbeat VALUES(0);")
    assert ipc.call(root, {"op": "catalogue"})["outcome"] == "unavailable"
    with closing(ipc.connect(root)) as db:
        db.execute("UPDATE heartbeat SET stamp=?", (time.time(),))
    result = ipc.call(root, {"op": "request", "request": {"idempotency_key": "test-key"}}, timeout=.1)
    assert result["outcome"] == "unknown" and result["request_key"] == "test-key"
    with closing(ipc.connect(root)) as db:
        assert db.execute("SELECT COUNT(*) FROM calls").fetchone()[0] == 0


class Echo:
    """Stands in for the broker behind the mailbox."""
    def __init__(self, root):
        self.stop_flag, self.asked = root / "STOP", 0

    def catalogue(self):
        self.asked += 1
        return {"actions": ["one"]}


@contextmanager
def mailbox(root):
    """The broker's end of the mailbox, in a thread."""
    stop, broker = threading.Event(), Echo(root)
    thread = threading.Thread(target=ipc.serve, args=(root, broker, stop), daemon=True)
    thread.start()
    try:
        until = time.monotonic() + 15
        while not ipc.call(root, {"op": "catalogue"}, timeout=1).get("actions"):
            assert thread.is_alive() and time.monotonic() < until
            time.sleep(.05)
        yield broker
    finally:
        stop.set()
        thread.join(30)
        assert not thread.is_alive()


class Watched:
    """A mailbox connection that calls `before(sql)` first and reports statements that met a lock."""
    def __init__(self, db, before, met):
        self.db, self.before, self.met = db, before, met

    def run(self, method, sql, *args):
        self.before(sql)
        try:
            return method(sql, *args)
        except sqlite3.OperationalError:
            self.met(sql)
            raise

    def execute(self, sql, *args):
        return self.run(self.db.execute, sql, *args)

    def executescript(self, sql):
        return self.run(self.db.executescript, sql)

    def close(self):
        self.db.close()


def watch(monkeypatch, before=lambda sql: None, met=lambda sql: None):
    real = ipc.connect
    monkeypatch.setattr(ipc, "connect", lambda root: Watched(real(root), before, met))
    monkeypatch.setattr(ipc, "MAX_AGE", 60)   # a slow test machine is not what these tests are about


@contextmanager
def locked_until(root, *events):
    """Lock the mailbox, as a slow write does, until every event has happened."""
    ready = threading.Event()

    def hold():
        with closing(sqlite3.connect(root / "inbox.db", timeout=30, isolation_level=None)) as db:
            db.execute("BEGIN EXCLUSIVE")
            ready.set()
            for event in events:
                event.wait(20)
            db.execute("ROLLBACK")

    thread = threading.Thread(target=hold)
    thread.start()
    assert ready.wait(30)
    try:
        yield
    finally:
        thread.join()


def test_the_broker_outlives_a_locked_mailbox(root, monkeypatch):
    gave_up = threading.Event()
    watch(monkeypatch, met=lambda sql: gave_up.set())
    with mailbox(root):
        gave_up.clear()
        with locked_until(root, gave_up):
            assert gave_up.wait(20)
        assert ipc.call(root, {"op": "catalogue"})["actions"] == ["one"]


def test_a_request_waits_for_a_locked_mailbox(root, monkeypatch):
    gave_up = threading.Event()
    watch(monkeypatch, met=lambda sql: sql.startswith("INSERT INTO calls") and gave_up.set())
    with mailbox(root) as broker:
        gave_up.clear()
        asked = broker.asked
        with locked_until(root, gave_up):
            assert ipc.call(root, {"op": "catalogue"}).get("actions") == ["one"]
        assert gave_up.is_set() and broker.asked == asked + 1


def test_an_answer_is_not_lost_while_the_mailbox_is_locked(root, monkeypatch):
    """The lock comes after the request was taken: neither side may give up on the answer."""
    taken, go, reader, writer = (threading.Event() for _ in range(4))

    def met(sql):
        if sql.startswith("SELECT answer"):
            reader.set()
        if sql.startswith("UPDATE calls SET answer"):
            writer.set()

    def catalogue(self):
        taken.set()
        assert go.wait(30)
        return {"actions": ["one"]}

    watch(monkeypatch, met=met)
    answers = []
    with mailbox(root):
        monkeypatch.setattr(Echo, "catalogue", catalogue)
        client = threading.Thread(target=lambda: answers.append(ipc.call(root, {"op": "catalogue"}, timeout=40)))
        client.start()
        assert taken.wait(30)
        reader.clear()
        writer.clear()
        with locked_until(root, reader, writer):
            go.set()
        client.join(60)
        assert reader.is_set() and writer.is_set()
    assert answers and answers[0].get("actions") == ["one"]


@pytest.mark.parametrize("error,code,told", [(sqlite3.OperationalError, sqlite3.SQLITE_BUSY, False),
                                             (sqlite3.OperationalError, sqlite3.SQLITE_IOERR, True),
                                             (sqlite3.DatabaseError, sqlite3.SQLITE_CORRUPT, True)])
def test_an_answer_in_hand_counts_even_if_its_row_cannot_be_deleted(root, monkeypatch, capsys, error, code, told):
    failed = []

    def before(sql):
        if sql.startswith("DELETE FROM calls WHERE ticket") and threading.current_thread() is threading.main_thread():
            problem = error("made up for this test")
            problem.sqlite_errorcode = code
            failed.append(sql)
            raise problem

    with mailbox(root):
        watch(monkeypatch, before=before)
        assert ipc.call(root, {"op": "catalogue"}).get("actions") == ["one"]
    assert failed and ("could not tidy up" in capsys.readouterr().err) is told


def test_a_known_answer_survives_a_closed_error_stream(root, monkeypatch):
    def before(sql):
        if sql.startswith("DELETE FROM calls WHERE ticket") and threading.current_thread() is threading.main_thread():
            raise sqlite3.DatabaseError("made up for this test")

    closed = io.StringIO()
    closed.close()
    with mailbox(root):
        watch(monkeypatch, before=before)
        for stream in (closed, None):
            with monkeypatch.context() as patch:
                patch.setattr(sys, "stderr", stream)
                answer = ipc.call(root, {"op": "catalogue"})
            assert answer.get("actions") == ["one"]


@pytest.mark.parametrize("message,said", [({"op": "request", "request": {"idempotency_key": "k"}}, "LATE"),
                                          ({"op": "status", "id": "k"}, "LATE_QUESTION")])
def test_what_is_taken_too_late_is_not_started_and_says_so(root, monkeypatch, message, said):
    """The clock jumps while the broker takes the call from the mailbox."""
    jump, asked = [0], []
    armed = threading.Event()

    def before(sql):
        if armed.is_set() and sql.startswith("UPDATE calls SET body=NULL"):
            armed.clear()
            jump[0] = 20

    watch(monkeypatch, before=before)
    monkeypatch.setattr(ipc, "dispatch", lambda broker, body: asked.append(body) or {"actions": ["one"]})
    monkeypatch.setattr(ipc, "time", SimpleNamespace(time=lambda: time.time() + jump[0], monotonic=time.monotonic,
                                                     sleep=time.sleep))
    with mailbox(root):
        monkeypatch.setattr(ipc, "MAX_AGE", 10)   # shorter than the jump, and the broker keeps rows for 30 seconds
        asked.clear()
        armed.set()
        answer = ipc.call(root, message)
        assert not armed.is_set() and answer == getattr(ipc, said) and not asked
    assert "nothing was done" in ipc.LATE["say"] and "nothing was done" not in ipc.LATE_QUESTION["say"]


@pytest.mark.parametrize("start,setting_takes,tries", [(0, 0, 3), (0, .03, 3), (2.48, .03, 0), (2.5, 0, 0), (14, 0, 0)])
def test_no_attempt_begins_after_the_time_is_up(monkeypatch, start, setting_takes, tries):
    clock, waits, began, ended = [start], [], [], []

    class Db:
        def execute(self, sql):
            clock[0] += setting_takes
            waits.append(int(sql.rpartition("=")[2]) / 1000)

    def step():
        began.append(clock[0])
        clock[0] += waits[-1]
        ended.append(clock[0])
        error = sqlite3.OperationalError("database is locked")
        error.sqlite_errorcode = sqlite3.SQLITE_BUSY
        raise error

    def sleep(seconds):
        clock[0] += seconds

    monkeypatch.setattr(ipc, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep))
    with pytest.raises(sqlite3.OperationalError if tries else TimeoutError):
        ipc.when_free(Db(), 2.5, step)
    assert len(began) == tries and all(at < 2.5 for at in began)
    assert all(at <= 2.5 + setting_takes + .001 for at in ended)   # later only by the moment that setting the limit takes


def test_two_clients_share_one_broker(root):
    from voice_broker import workflow
    workflow.save_private(root / "workflow.json", dict(workflow.DEFAULTS, window=90, ceiling=30))
    # Windows are only spoken of with an agent connected. Without a phone its program is not looked at.
    profile = json.loads((root / "desktop.json").read_bytes())
    workflow.save_private(root / "desktop.json", dict(profile, tools={"git": "git", "codex": "codex"}))
    prefix = [sys.executable, "-m", "voice_broker.desktop", "--profile", str(root)]
    proc = subprocess.Popen([*prefix, "serve"])
    async def probe():
        params = StdioServerParameters(command=sys.executable, args=[*prefix[1:], "mcp"], env=dict(os.environ))
        async with stdio_client(params) as pipes, ClientSession(*pipes) as session:
            init = await session.initialize()
            assert "named window of 30 minutes" in init.instructions
            assert "session window" in " ".join(init.instructions.split())
            assert {tool.name for tool in (await session.list_tools()).tools} == {"ops_list", "ops_check", "ops_run"}
            listed = await session.call_tool("ops_list", {})
            assert "desktop.status" in str(listed.content)
            result = await session.call_tool("ops_run", {"action": "desktop.status", "request_key": "once"})
            # A duplicate may arrive while the first caller is still running.
            assert not result.is_error
            receipt = result.structured_content
            assert receipt["outcome"] in ("running", "done")
            final = await session.call_tool("ops_check", {"request_id": receipt["id"]})
            assert not final.is_error
            settled = final.structured_content
            assert settled["id"] == receipt["id"] and settled["outcome"] == "done"
            assert settled["result"]["exit_code"] == 0
            assert "Desktop broker ready" in settled["result"]["output"]
            return settled["id"]
    async def both():
        first, second = await asyncio.gather(probe(), probe())
        assert first == second
    try:
        until = time.monotonic() + 15
        while not ipc.call(root, {"op": "catalogue"}, timeout=1).get("actions"):
            assert proc.poll() is None and time.monotonic() < until
            time.sleep(.05)
        subprocess.run([*prefix, "doctor"], check=True, timeout=15)
        assert subprocess.run([*prefix, "serve"], timeout=10).returncode != 0
        asyncio.run(asyncio.wait_for(both(), 45))
        with closing(sqlite3.connect(root / "broker.db")) as db:
            assert db.execute("SELECT count(*) FROM approvals WHERE idem_key='once'").fetchone()[0] == 1
        subprocess.run([*prefix, "stop"], check=True, timeout=15)
        assert proc.wait(timeout=10) == 0
        assert ipc.call(root, {"op": "catalogue"})["outcome"] == "unavailable"
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=10)


def test_configuration_is_transactional(root, monkeypatch):
    from argparse import Namespace
    for name in ("STATE", "REPO", "TOOLS", "OPTIONS"):
        monkeypatch.setattr(sessions, name, getattr(sessions, name))
    repo = root.parent / "Docs Project"
    (repo / ".git").mkdir(parents=True)
    opts = Namespace(ntfy="https://notify.example.org", approval="https://phone.example.org",
                     topic="sample", agent=["codex"], workspace=repo)
    monkeypatch.setattr(desktop, "require_standard_user", lambda: None)
    monkeypatch.setattr(policy, "discover", lambda name: sys.executable)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(desktop, "getpass", lambda prompt: "dummy-token")
    with monkeypatch.context() as m:
        def refuse(*a):
            raise OSError("test interruption")
        m.setattr(Path, "replace", refuse)
        with pytest.raises(OSError):
            desktop.configure(root, opts)
    assert not (root / "profile.new").exists() and not (root / "ntfy-token").exists()
    desktop.configure(root, opts)
    cfg = policy.load(root)
    assert "worker.codex_sessions" in cfg.actions
    assert "worker.hermes_sessions" not in cfg.actions
    assert "dummy-token" not in (root / "desktop.json").read_text()
    with pytest.raises(ValueError):
        desktop.configure(root, opts)


def test_native_codex_sandbox():
    original = sessions.TOOLS
    try:
        sessions.TOOLS = {"codex": sys.executable}
        argv = sessions.codex_command("-", "/workspace")
        assert "workspace-write" in argv and "sandbox_workspace_write.network_access=false" in argv
        if os.name == "nt":
            assert 'windows.sandbox="unelevated"' in argv
    finally:
        sessions.TOOLS = original


def test_codex_sends_no_usage_reports(monkeypatch):
    monkeypatch.setattr(sessions, "TOOLS", {"codex": sys.executable})
    for thread in ("-", "0198c0de-0000-7000-8000-000000000001"):     # a new turn and a resumed one
        argv = sessions.codex_command(thread, "/workspace")
        assert argv[argv.index("analytics.enabled=false") - 1] == "-c"


def test_private_profile_rejects_repo_inside_state(root):
    with pytest.raises(ValueError):
        policy.actions(["arbitrary"], root.as_posix())
    (root / "ntfy-token").write_text("dummy")
    (root / "desktop.json").write_text(json.dumps({
        "format": 1, "tools": {"codex": sys.executable, "git": sys.executable},
        "workspace": root.as_posix(), "phone": {"approval": "https://phone.example.org",
        "ntfy": "https://notify.example.org", "topic": "preview"}}))
    with pytest.raises(ValueError, match="separate"):
        policy.load(root)


@pytest.mark.parametrize("agent", ["codex", "hermes"])
def test_worker_round_trip_with_offline_process(root, configured, monkeypatch, agent):
    """Use a real child process, synthetic CLI output and the real session database."""
    stub = """import json,sys
agent=sys.argv[1]
message=sys.stdin.buffer.read().decode()
if agent == "hermes":
    payload=json.loads(message)
    assert len(payload['history']) == (0 if payload['text']=='first' else 2)
    print(json.dumps('received '+payload['text']))
else:
    print(json.dumps({'type':'thread.started','thread_id':'175a863e-9e97-4c0e-bad2-070c3600e394'}))
    print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'received '+message}}))
"""
    monkeypatch.setattr(sessions, agent+"_command", lambda *args: [sys.executable, "-IB", "-c", stub, agent])
    turns = []
    monkeypatch.setattr(sessions, "launch", turns.append)
    runner = policy.DesktopRunner()
    def invoke(verb, *args):
        reply = runner.run([agent+"-"+verb, *args], 10, 4096)
        assert reply.exit_code == 0
        return reply.output
    invoke("start", sessions.REPO.as_posix(), "test", "first")
    for question in ("first", "next"):
        if question == "next":
            target = invoke("resolve", "test", "message")
            invoke("message", target, question)
        with closing(sessions.database()) as db:
            sessions.worker(db, turns[-1])
        assert invoke("answer", "test", "1").split("\n", 1)[1] == "received " + question
    assert "received first" in invoke("transcript", "test", "1")
    invoke("end", invoke("resolve", "test", "end"))
    assert "No managed" in invoke("list")


def test_worker_environment_does_not_forward_provider_settings(monkeypatch):
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_BASE_URL", "PYTHONPATH", "NODE_OPTIONS"):
        monkeypatch.setenv(name, "private-test-value")
    forwarded = sessions.desktop_environment()
    assert "private-test-value" not in forwarded.values()
    assert "PATH" in forwarded


@pytest.mark.parametrize("layout", ["nested", "hoisted", "bundled"])
def test_npm_codex_binary(tmp_path, layout):
    root = tmp_path.resolve() / "npm tools"
    package = root / "node_modules/@openai/codex"
    (package / "bin").mkdir(parents=True)
    (package / "bin/codex.js").touch()
    shim = root / "codex.cmd"
    shim.write_text("never execute a command script")
    assert policy.npm_codex(shim, "AMD64") is None
    base = {"nested": package / "node_modules/@openai/codex-win32-x64",
            "hoisted": package.parent / "codex-win32-x64", "bundled": package}[layout]
    exe = base / "vendor/x86_64-pc-windows-msvc/bin/codex.exe"
    exe.parent.mkdir(parents=True)
    exe.touch(mode=0o700)
    assert policy.npm_codex(shim, "AMD64") == str(exe)
    assert policy.npm_codex(shim, "other") is None
    assert policy.npm_codex("codex.cmd", "AMD64") is None
    assert policy.npm_codex(shim, "ARM64") is None
