"""Public package acceptance checks. No external accounts or model calls."""
import asyncio
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import pytest

from voice_broker import config, core, demo

BASE = Path(__file__).resolve().parents[1]


def test_demo(capsys):
    demo.main()
    outcomes = capsys.readouterr().out.splitlines()
    assert [s.split()[-1] for s in outcomes if "->" in s] == [
        "pending", "done", "pending", "done", "pending"
    ]


def test_worker_policy():
    cfg = config.load(BASE / "examples/worker.toml")
    assert not cfg.free
    assert len(cfg.actions["worker.window"].window) == 6
    for name in cfg.actions["worker.window"].window:
        assert cfg.actions[name].tier == "B"
    assert all("interrupt" not in name for name in cfg.actions["worker.window"].window)


def test_target_binding(tmp_path, monkeypatch):
    tmp_path = tmp_path.resolve()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    spec = importlib.util.spec_from_file_location("worker", BASE / "voice_broker/workers/managed_sessions.py")
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    root = tmp_path / "workspace"
    root.mkdir()
    (root / ".git").mkdir()
    assert worker.validate_folder(root.as_posix(), "hermes") == root
    with pytest.raises(ValueError):
        worker.validate_folder(str(tmp_path), "hermes")
    monkeypatch.setattr(worker, "launch", lambda turn: None)
    with worker.database() as db:
        def run(*args):
            return worker.dispatch(db, args, lambda p: worker.validate_folder(p, None))
        run("hermes-start", root.as_posix(), "check", "hello")
        db.execute("UPDATE sessions SET status='idle'")
        db.commit()
        target = run("hermes-resolve", "check", "end")
        run("hermes-end", target)
        run("hermes-start", root.as_posix(), "check", "different session")
        with pytest.raises(ValueError):
            run("hermes-end", target)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux service peer credentials")
def test_local_mcp(tmp_path):
    sock = tmp_path / "broker.sock"
    env = dict(os.environ, VOICE_BROKER_CONFIG=str(BASE / "examples/broker.toml"),
               VOICE_BROKER_STATE=str(tmp_path), VOICE_BROKER_SOCKET=str(sock))
    async def probe():
        params = StdioServerParameters(command=sys.executable,
                                       args=["-m", "voice_broker.mcp_adapter"], env=env)
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                hello = await session.initialize()
                guidance = " ".join(hello.instructions.split())
                assert "reuse an approved session window" in guidance
                assert "Never route privileged work through a session" in guidance
                assert "Never resubmit" in guidance
                assert {t.name for t in (await session.list_tools()).tools} == {
                    "ops_check", "ops_list", "ops_run"
                }
                listed = await session.call_tool("ops_list", {})
                assert "demo.uptime" in str(listed.content)
                run = await session.call_tool("ops_run", {"action": "demo.uptime"})
                assert not run.is_error
                assert "done" in str(run.content)

    # Real Unix socket, process boundary and MCP transport. No HTTP listener.
    code = """
import asyncio, os
from pathlib import Path
from voice_broker.server import build_broker, serve_socket
broker, _ = build_broker(Path(os.environ["VOICE_BROKER_CONFIG"]), Path(os.environ["VOICE_BROKER_STATE"]))
asyncio.run(serve_socket(broker, Path(os.environ["VOICE_BROKER_SOCKET"]), os.getuid()))
"""
    proc = subprocess.Popen([sys.executable, "-c", code], env=env)
    try:
        for _ in range(150):
            if sock.exists() or proc.poll() is not None:
                break
            time.sleep(.02)
        assert sock.exists()
        asyncio.run(asyncio.wait_for(probe(), 20))
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_passkey_missing_policy(tmp_path, monkeypatch, capsys):
    from voice_broker import enrol
    monkeypatch.setenv("VOICE_BROKER_CONFIG", str(tmp_path / "missing"))
    assert enrol.main([]) == 1
    assert "configuration" in capsys.readouterr().err


@pytest.mark.parametrize("kind,value", [("session", "demo/../bad"), ("sessions", "docs, demo/../bad")])
def test_parent_segments_rejected(kind, value):
    import json
    from voice_broker import core
    action = config.Action("preview", "B", ("echo", "{name}"), params=(("name", kind),))
    with pytest.raises(core.RequestError):
        core._param_values(action, json.dumps({"name": value}))


def test_listener_requires_explicit_plain_http_address():
    from voice_broker.server import listener_address
    assert listener_address("http://127.0.0.1:8790") == ("127.0.0.1", 8790)
    for address in ("https://localhost:443", "http://localhost", "http://0.0.0.0:8790",
                    "http://localhost:1234/path", "http://user@localhost:8790"):
        with pytest.raises(ValueError):
            listener_address(address)


def test_every_phone_button_uses_the_address_the_phone_can_reach():
    """0.1.0a6 sent Approve, Deny and Stop to the broker's own loopback address."""
    import json
    from voice_broker import notify, server
    cfg = config.load(BASE / "examples/broker.toml")
    assert server.listener_address(cfg.listen) == ("127.0.0.1", 8790)
    posted = []
    phone = notify.NtfyNotifier(cfg.ntfy_url, cfg.ntfy_topic, cfg.ntfy_token_file, cfg.approval_url, cfg.passkey_url)
    phone._post = posted.append
    waiting = dict(id="a" * 32, kind="action", target="demo.preview", tier="B")
    phone.send(waiting, "token", "details")
    phone.send(waiting, "token", "details", review="either")
    phone.window_notice("ran", "details", "b" * 32, "stop")
    urls = [action["url"] for message in posted for action in message["actions"]]
    labels = {action["label"] for message in posted for action in message["actions"]}
    assert {"Approve", "Deny", "Stop the window", "Read and approve"} <= labels
    assert all(url.startswith("https://phone.example.org/") for url in urls), json.dumps(urls)


@pytest.mark.parametrize("settings", [
    dict(approval_url="http://127.0.0.1:8790", listen="http://127.0.0.1:8790"),
    dict(approval_url="http://localhost:8790", passkey_url="https://phone.example.org", rp_id="phone.example.org"),
    dict(approval_url="https://phone.example.org"),
    dict(approval_url="http://" + "127.8.0.1:8790"),
    dict(approval_url="http://phone.example.org:8790", passkey_url="https://localhost"),
])
def test_an_address_the_phone_cannot_use_is_refused(settings):
    policy = {"broker": dict(ssh_key="x", known_hosts="x", **settings),
              "ntfy": dict(url="https://notify.example.org", topic="x", token_file="x")}
    with pytest.raises(config.ConfigError, match="approval_url|passkey_url"):
        config.parse(policy, "test")


def test_the_example_policy_is_part_of_a_clean_checkout():
    """The ignore rule for real policies once swallowed examples/broker.toml."""
    git = subprocess.run(["git", "-C", str(BASE), "check-ignore", "--no-index", "examples/broker.toml", "broker.toml"],
                         capture_output=True, text=True)
    if git.returncode == 128:
        pytest.skip("not a Git checkout")
    assert git.stdout.split() == ["broker.toml"]


@pytest.mark.skipif(sys.platform != "linux", reason="Uses a second loopback address as the phone's side")
def test_the_buttons_work_through_a_proxy(tmp_path):
    """Press what the phone got: Deny, Approve and Stop, each sent to a proxy in front of the listener."""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import json
    import threading
    import urllib.request
    from voice_broker import server

    received, forwarded, addresses = [], [], {}

    class Ntfy(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    class Proxy(Ntfy):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            forwarded.append(self.path)
            onward = urllib.request.Request(addresses["listen"] + self.path, body, {"Content-Type": "application/json"})
            with urllib.request.urlopen(onward, timeout=5) as answer:
                data = answer.read()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(data)

    def serve(handler, address, kind=HTTPServer):
        web = kind((address, 0), handler)
        threading.Thread(target=web.serve_forever, daemon=True).start()
        return web, f"http://{address}:{web.server_port}"

    public = "https://phone.example.org"

    def press(message, label):
        button = next(a for a in message["actions"] if a["label"] == label)
        assert button["url"].startswith(public + "/")
        # The name would lead the phone to the proxy; here the proxy is a second loopback address.
        there = button["url"].replace(public, addresses["phone"])
        call = urllib.request.Request(there, button["body"].encode(), button["headers"])
        with urllib.request.urlopen(call, timeout=5) as answer:
            return json.loads(answer.read())

    ntfy, addresses["ntfy"] = serve(Ntfy, "127.0.0.1")
    proxy, addresses["phone"] = serve(Proxy, "127.0.0.2")
    (tmp_path / "token").write_text("synthetic")
    # The listener's port is only known once it is bound, so bind it first and swap the handler in.
    listener, addresses["listen"] = serve(Ntfy, "127.0.0.1", server.BoundedHTTPServer)
    policy = (BASE / "examples/broker.toml").read_text()
    for name, value in dict(approval_url=public, listen=addresses["listen"], url=addresses["ntfy"],
                            token_file=str(tmp_path / "token")).items():
        old = next(row for row in policy.splitlines() if row.startswith(name + " ="))
        policy = policy.replace(old, f'{name} = "{value}"')
    (tmp_path / "broker.toml").write_text(policy)
    broker, cfg = server.build_broker(tmp_path / "broker.toml", tmp_path)
    listener.RequestHandlerClass = server.decide_handler(broker)
    assert server.listener_address(cfg.listen)[1] == listener.server_port

    def ask(action, **params):
        return broker.request({"kind": "action", "target": action, "params": params}, "test")

    try:
        refused = ask("demo.preview", name="docs")
        press(received[-1], "Deny")
        assert broker.wait_status(refused["id"], 3)["state"] == "denied"
        window = ask("demo.window", minutes="5", sessions="docs")
        press(received[-1], "Approve")
        assert broker.wait_status(window["id"], 3)["state"] == "done"
        assert ask("demo.preview", name="docs")["state"] == "done"  # inside the window, with a notice
        press(received[-1], "Stop the window")
        assert ask("demo.preview", name="docs")["state"] == "pending"
        assert forwarded == ["/decide"] * 3
    finally:
        for web in (ntfy, proxy, listener):
            web.shutdown()
            web.server_close()


def test_a_window_does_not_promise_what_its_actions_cannot_do():
    """The example's window only covers a preview, so the phone must not say that it starts sessions."""
    cfg = config.load(BASE / "examples/broker.toml")
    plan = core.build_plan(cfg, {"kind": "action", "target": "demo.window",
                                 "command": core.params_command({"minutes": "5", "sessions": "docs"})})
    listed = plan.details.split("WITHOUT a further tap:\n")[1].split("\n")
    assert listed[0].strip() == "demo.preview: Print the session name without starting an agent." and listed[1].startswith("If one of them can start")
    assert "starting a new session" not in plan.details and "ending it" not in plan.details


def test_the_desktop_texts_say_that_the_passkey_is_a_choice():
    """At first no real desktop action is level C, so no page may say that the passkey protects one."""
    from voice_broker import desktop_policy
    table = desktop_policy.actions({"codex", "hermes"}, "/x")
    assert [name for name, action in table.items() if action["tier"] == "C"] == ["desktop.verify"]
    page = "".join((BASE / "voice_broker/ui" / name).read_text(encoding="utf-8") for name in ("words.js", "app.js"))
    assert "An action asks for it if you choose so under Permissions" in page and "sensitive actions" not in page
