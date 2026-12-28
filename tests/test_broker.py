"""voice-broker behaviour: each test is one rule from the approval policy."""

from __future__ import annotations

from contextlib import suppress
import json
import socket
import sys
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from voice_broker import config, core, plain, store as st
from voice_broker.audit import Audit
from voice_broker.runner import Result, powershell_encoded, ssh_argv
from voice_broker.server import decide_handler, dispatch, peer_uid

service = pytest.mark.skipif(sys.platform != "linux", reason="Only the Linux service does this")

TOML = """
[broker]
ssh_key = "/var/lib/voice-broker/ssh/id_ed25519"
known_hosts = "/etc/voice-broker/known_hosts"
approval_url = "http://192.0.2.1:8790"
approval_seconds = 120
max_pending = 2
max_per_hour = 10
max_instant_per_hour = 10

[ntfy]
url = "http://127.0.0.1:8085"
topic = "sample-topic"
token_file = "/etc/voice-broker/ntfy-token"

[hosts.vps]
address = "203.0.113.5"
user = "ops"

[hosts.windows]
address = "192.0.2.9"
user = "voiceops"
shell = "powershell"

[actions."status.uptime"]
tier = "A"
argv = ["uptime"]
description = "Home server uptime"

[actions."vps.docker_ps"]
tier = "A"
host = "vps"
argv = ["docker", "ps", "--format", "{{.Names}}"]

[actions."vps.restart_web"]
tier = "B"
host = "vps"
argv = ["sudo", "/usr/local/sbin/ops-restart", "demoapp-web"]

[actions."deploy.demoapp"]
tier = "C"
host = "vps"
argv = ["deploy-demoapp"]

[free.win_run]
host = "windows"
tier = "B"

[free.vps_exec]
host = "vps"
tier = "C"
"""


class FakeRunner:
    def __init__(self, exit_code: int = 0) -> None:
        self.calls: list[list[str]] = []
        self.stdins: list[bytes | None] = []  # what each call was sent on standard input
        self.exit_code = exit_code

    def run(self, argv: list[str], timeout: int, cap: int, stdin: bytes | None = None) -> Result:
        self.calls.append(argv)
        self.stdins.append(stdin)
        return Result(self.exit_code, "out", 0.01, False)


class FakeNotifier:
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[tuple[dict[str, Any], str, str]] = []
        self.reviews: list[bool] = []
        self.heads: list[tuple[str, str]] = []   # (label, head): the plain words above the request
        self.fail = fail

    def send(self, approval: dict[str, Any], token: str, details: str, review: Any = "",
             label: str = "", says: str = "", queue: str = "") -> None:
        if self.fail:
            raise OSError("unreachable")
        self.sent.append((approval, token, details))
        self.reviews.append(review)
        self.heads.append((label, plain.head(says, queue) if says else ""))

    def notice(self, title: str, text: str, priority: int = 3) -> None:
        """Announcements (a passkey was added) are not approvals; most tests ignore them."""


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def world(tmp_path: Path):
    cfg_file = tmp_path / "broker.toml"
    cfg_file.write_text(TOML)
    runner, notifier, clock = FakeRunner(), FakeNotifier(), Clock()
    broker = core.Broker(lambda: config.load(cfg_file), st.Store(tmp_path / "b.db"), runner, notifier,
                         Audit(tmp_path / "audit.jsonl"), tmp_path / "STOP", clock)
    return broker, runner, notifier, clock, tmp_path


def wait_settled(broker: core.Broker, approval_id: str) -> dict[str, Any]:
    for _ in range(100):
        view = broker.view(broker.store.get(approval_id))
        if view["state"] in core.SETTLED:
            return view
        time.sleep(0.02)
    raise AssertionError("never settled")


def test_tier_a_runs_at_once_and_is_audited(world):
    broker, runner, notifier, _, tmp = world
    out = broker.request({"kind": "action", "target": "status.uptime"}, "voice")
    assert out["state"] == st.DONE and runner.calls == [["uptime"]] and not notifier.sent
    # the result is stored before the audit line is written, so wait a moment for the line
    for _ in range(100):
        events = [json.loads(line)["event"] for line in (tmp / "audit.jsonl").read_text().splitlines()]
        if len(events) == 2:
            break
        time.sleep(0.01)
    assert events == ["requested", "executed"]


def test_a_remote_action_goes_over_hardened_ssh(world):
    broker, runner, *_ = world
    broker.request({"kind": "action", "target": "vps.docker_ps"}, "voice")
    argv = runner.calls[0]
    assert argv[:3] == ["ssh", "-F", "/dev/null"]
    for opt in ("StrictHostKeyChecking=yes", "IdentitiesOnly=yes", "ForwardAgent=no", "ClearAllForwardings=yes"):
        assert opt in argv
    assert "ops@203.0.113.5" in argv and argv[-1] == "docker ps --format '{{.Names}}'"


def test_tier_b_waits_for_the_phone_and_shows_the_exact_command(world):
    broker, runner, notifier, *_ = world
    out = broker.request({"kind": "free", "target": "win_run", "command": "Get-Process | Sort CPU"}, "voice")
    assert out["state"] == st.PENDING and not runner.calls
    approval, token, details = notifier.sent[0]
    assert "Get-Process | Sort CPU" in details and "arbitrary code as voiceops" in details
    assert approval["token_hash"] == core.token_hash(token) and token not in json.dumps(out)


def test_approval_runs_once_and_only_with_the_right_token(world):
    broker, runner, notifier, *_ = world
    out = broker.request({"kind": "action", "target": "vps.restart_web"}, "voice")
    token = notifier.sent[0][1]
    assert broker.decide(out["id"], "wrong", "approve")["ok"] is False
    assert broker.decide(out["id"], token, "approve")["ok"] is True
    # A second tap (a double tap, or the same notification on a second device) runs nothing more,
    # and answers success: the phone shows any other answer as "failed".
    again = broker.decide(out["id"], token, "approve")
    assert again["ok"] is True and again["reason"] == "already approved"
    assert wait_settled(broker, out["id"])["state"] == st.DONE and len(runner.calls) == 1
    assert broker.decide(out["id"], token, "approve")["reason"] == "already approved"   # after it ran, too
    assert broker.decide(out["id"], token, "deny")["ok"] is False   # too late to deny: that is shown
    assert broker.decide(out["id"], "wrong", "approve")["ok"] is False


def test_concurrent_approvals_run_it_once(world):
    broker, runner, notifier, *_ = world
    out = broker.request({"kind": "action", "target": "vps.restart_web"}, "voice")
    token = notifier.sent[0][1]
    results: list[dict[str, Any]] = []
    threads = [threading.Thread(target=lambda: results.append(broker.decide(out["id"], token, "approve")))
               for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    wait_settled(broker, out["id"])
    # one tap approved it; every other one is told it was approved already, and none runs it again
    assert [r.get("reason") for r in results].count("already approved") == 7
    assert all(r["ok"] for r in results) and len(runner.calls) == 1


def test_deny_never_runs(world):
    broker, runner, notifier, *_ = world
    out = broker.request({"kind": "action", "target": "vps.restart_web"}, "voice")
    assert broker.decide(out["id"], notifier.sent[0][1], "deny")["state"] == st.DENIED
    assert broker.decide(out["id"], notifier.sent[0][1], "approve")["ok"] is False and not runner.calls


def test_an_expired_approval_does_not_run(world):
    broker, runner, notifier, clock, _ = world
    out = broker.request({"kind": "action", "target": "vps.restart_web"}, "voice")
    clock.now += 121
    assert broker.decide(out["id"], notifier.sent[0][1], "approve")["state"] == st.EXPIRED and not runner.calls


def test_changed_settings_cancel_a_waiting_approval(world):
    broker, runner, notifier, _, tmp = world
    out = broker.request({"kind": "action", "target": "vps.restart_web"}, "voice")
    (tmp / "broker.toml").write_text(TOML.replace("demoapp-web", "demoapp-api"))
    answer = broker.decide(out["id"], notifier.sent[0][1], "approve")
    assert answer["state"] == st.CANCELLED and not runner.calls


def test_the_stop_flag_blocks_execution(world):
    broker, runner, notifier, _, tmp = world
    (tmp / "STOP").touch()
    assert broker.request({"kind": "action", "target": "status.uptime"}, "voice")["state"] == st.REFUSED
    out = broker.request({"kind": "action", "target": "vps.restart_web"}, "voice")
    broker.decide(out["id"], notifier.sent[0][1], "approve")
    assert wait_settled(broker, out["id"])["state"] == st.REFUSED and not runner.calls


@pytest.mark.parametrize("req", [{"kind": "action", "target": "deploy.demoapp"},
                                 {"kind": "free", "target": "vps_exec", "command": "rm -rf /"}])
def test_tier_c_is_refused_for_now(world, req):
    broker, runner, notifier, *_ = world
    out = broker.request(req, "voice")
    assert out["state"] == st.REFUSED and "fingerprint" in out["say"] and not runner.calls and not notifier.sent


@pytest.mark.parametrize("req", [
    {"kind": "shell", "target": "x"},
    {"kind": "action", "target": "nope"},
    {"kind": "free", "target": "bash", "command": "id"},
    {"kind": "free", "target": "win_run", "command": ""},
    {"kind": "free", "target": "win_run", "command": "x" * (core.MAX_COMMAND_CHARS + 1)},
    {"kind": "free", "target": "win_run", "command": "a\x00b"},
])
def test_malformed_or_unknown_requests_are_refused(world, req):
    broker, runner, notifier, *_ = world
    assert broker.request(req, "voice")["state"] == st.REFUSED and not runner.calls and not notifier.sent


def test_a_retried_request_returns_the_same_record(world):
    broker, _, notifier, *_ = world
    req = {"kind": "action", "target": "vps.restart_web", "idempotency_key": "call-1"}
    first, second = broker.request(req, "voice"), broker.request(req, "voice")
    assert first["id"] == second["id"] and len(notifier.sent) == 1


def test_waiting_approvals_are_capped(world):
    broker, *_ = world
    states = [broker.request({"kind": "action", "target": "vps.restart_web"}, "voice")["state"] for _ in range(3)]
    assert states == [st.PENDING, st.PENDING, st.REFUSED]


def test_requests_per_hour_are_capped(world):
    broker, *_ = world
    states = [broker.request({"kind": "action", "target": "status.uptime"}, "voice")["state"] for _ in range(11)]
    assert states[:10] == [st.DONE] * 10 and states[10] == st.REFUSED


def test_an_unreachable_phone_means_nothing_runs(world):
    broker, runner, *_ = world
    broker.notifier = FakeNotifier(fail=True)
    out = broker.request({"kind": "action", "target": "vps.restart_web"}, "voice")
    assert out["state"] == st.FAILED and "couldn't reach your phone" in out["say"] and not runner.calls


def test_powershell_commands_are_encoded_not_quoted():
    cfg = config.parse(__import__("tomllib").loads(TOML), "v")
    argv = ssh_argv(cfg, cfg.hosts["windows"], powershell_encoded("Write-Output 'a; b'"))
    assert argv[-1].startswith("C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe "
                               "-NoProfile -NonInteractive -EncodedCommand ") and ";" not in argv[-1]


@service
def test_the_socket_answers_only_the_allowed_user(world):
    broker, *_ = world
    a, b = socket.socketpair(socket.AF_UNIX)
    try:
        assert peer_uid(a) == __import__("os").getuid()
    finally:
        a.close()
        b.close()
    assert dispatch(broker, {"op": "nope"})["error"]
    assert dispatch(broker, "not an object")["error"]
    assert dispatch(broker, {"op": "catalogue"})["actions"]


def test_the_phone_endpoint_takes_only_post_decide(world):
    broker, runner, notifier, *_ = world
    out = broker.request({"kind": "action", "target": "vps.restart_web"}, "voice")
    http = ThreadingHTTPServer(("127.0.0.1", 0), decide_handler(broker))
    threading.Thread(target=http.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{http.server_address[1]}"
    try:
        def post(path: str, body: dict[str, Any]) -> int:
            req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
                                         headers={"Content-Type": "application/json"})
            try:
                return urllib.request.urlopen(req, timeout=5).status
            except urllib.error.HTTPError as exc:
                return exc.code
        assert post("/other", {}) == 404
        assert post("/decide", {"id": out["id"], "token": "bad", "decision": "approve"}) == 403
        assert post("/decide", {"id": out["id"], "token": notifier.sent[0][1], "decision": "approve"}) == 200
        assert wait_settled(broker, out["id"])["state"] == st.DONE
    finally:
        http.shutdown()


# -- round 2 fixes ----------------------------------------------------

@pytest.mark.parametrize("bad", ["rm -rf /\u202e# safe", "echo \x1b[2Jhidden", "a\u2028b", "x\u200bz"])
def test_hidden_or_control_characters_are_refused(world, bad):
    broker, runner, notifier, *_ = world
    out = broker.request({"kind": "free", "target": "win_run", "command": bad}, "voice")
    assert out["state"] == st.REFUSED and "hidden, control or unusual blank character" in out["say"] and not notifier.sent


def test_voice_text_is_fenced_in_the_notification(world):
    broker, _, notifier, *_ = world
    broker.request({"kind": "free", "target": "win_run", "command": "Get-Date\nGet-Process"}, "voice")
    details = notifier.sent[0][2]
    assert core.UNTRUSTED_START in details and details.rstrip().endswith(core.UNTRUSTED_END)
    assert "> Get-Date\n> Get-Process\n" + core.UNTRUSTED_END in details


def test_an_idempotency_key_reused_for_other_content_is_refused(world):
    broker, *_ = world
    broker.request({"kind": "action", "target": "vps.restart_web", "idempotency_key": "k"}, "voice")
    other = broker.request({"kind": "free", "target": "win_run", "command": "id", "idempotency_key": "k"}, "voice")
    assert other["state"] == st.REFUSED and "different request" in other["say"]


def test_concurrent_requests_cannot_pass_the_waiting_cap(world):
    broker, _, notifier, *_ = world
    states: list[str] = []
    threads = [threading.Thread(target=lambda: states.append(
        broker.request({"kind": "action", "target": "vps.restart_web"}, "voice")["state"])) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert states.count(st.PENDING) == 2 and len(notifier.sent) == 2


def test_changed_notification_settings_need_a_restart(world):
    broker, runner, notifier, _, tmp = world
    (tmp / "broker.toml").write_text(TOML.replace('topic = "sample-topic"', 'topic = "other"'))
    out = broker.request({"kind": "action", "target": "status.uptime"}, "voice")
    assert out["state"] == st.REFUSED and "restart the broker" in out["say"] and not runner.calls


@service
def test_the_real_runner_keeps_only_the_cap_and_kills_on_timeout():
    from voice_broker.runner import SubprocessRunner
    import sys
    noisy = SubprocessRunner().run([sys.executable, "-c", "print('x' * 2_000_000)"], timeout=20, cap=100)
    assert noisy.exit_code == 0 and len(noisy.output) == 100 and noisy.truncated
    slow = SubprocessRunner().run([sys.executable, "-c", "import time; time.sleep(30)"], timeout=1, cap=100)
    assert slow.exit_code == 124 and "[timed out]" in slow.output and slow.seconds < 10


def test_the_phone_endpoint_limits_connections(world):
    from voice_broker.server import BoundedHTTPServer
    broker, *_ = world
    http = BoundedHTTPServer(("127.0.0.1", 0), decide_handler(broker), max_connections=1)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    port = http.server_address[1]
    hog = socket.create_connection(("127.0.0.1", port))
    time.sleep(0.3)
    try:
        second = socket.create_connection(("127.0.0.1", port))
        second.settimeout(3)
        answer = b""
        with suppress(ConnectionError):  # a system may also say "reset" for what was closed unread
            second.sendall(b"POST /decide HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\n\r\n{}")
            answer = second.recv(100)
        assert answer == b""  # closed without an answer; one that stays open runs into the time limit
        second.close()
    finally:
        hog.close()
        http.shutdown()


# -- round 3 fixes ----------------------------------------------------

@service
def test_the_runner_times_out_even_after_output_closes_and_kills_descendants(tmp_path):
    from voice_broker.runner import SubprocessRunner
    import sys
    marker = tmp_path / "child.pid"
    script = (
        "import os, subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)'])\n"
        f"open({str(marker)!r}, 'w').write(str(child.pid))\n"
        "os.close(1); os.close(2)\n"
        "time.sleep(60)\n"
    )
    result = SubprocessRunner().run([sys.executable, "-c", script], timeout=2, cap=100)
    assert result.exit_code == 124 and result.seconds < 15
    child = int(marker.read_text())
    time.sleep(0.5)
    with pytest.raises(ProcessLookupError):
        __import__("os").kill(child, 0)


def test_unfinished_records_are_marked_interrupted_at_startup(world):
    broker, runner, notifier, clock, tmp = world
    out = broker.request({"kind": "action", "target": "vps.restart_web"}, "voice")
    broker.store.transition(out["id"], st.PENDING, st.RUNNING)
    restarted = core.Broker(broker.load_config, broker.store, runner, notifier, broker.audit, tmp / "STOP", clock)
    view = restarted.wait_status(out["id"], 0)
    assert view["state"] == st.INTERRUPTED and "can't tell whether it ran or finished" in view["say"]


def test_a_request_can_be_checked_by_its_key(world):
    broker, *_ = world
    out = broker.request({"kind": "action", "target": "vps.restart_web", "idempotency_key": "voice-123"}, "voice")
    assert broker.wait_status("voice-123", 0)["id"] == out["id"]


def test_duplicate_keys_in_an_old_store_are_migrated(tmp_path):
    import sqlite3
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.executescript(st.SCHEMA + "CREATE INDEX approvals_idem ON approvals(idem_key);")
    for n in range(3):
        con.execute(f"INSERT INTO approvals({','.join(st.FIELDS)}) VALUES({','.join('?' for _ in st.FIELDS)})",
                    [f"id{n}", "action", "t", None, "voice", "A", "p", "h", None, "done", n, n, "dup", None])
    con.commit()
    con.close()
    store = st.Store(db)
    assert store.by_any_key("dup")["id"] == "id2" and store.get("id0")["idem_key"] is None


def test_the_audit_log_rotates(tmp_path, monkeypatch):
    from voice_broker import audit as audit_mod
    monkeypatch.setattr(audit_mod, "MAX_LOG_BYTES", 200)
    log = audit_mod.Audit(tmp_path / "audit.jsonl")
    for n in range(40):
        log.write("event", n=n)
    assert (tmp_path / "audit.jsonl.1").exists() and (tmp_path / "audit.jsonl").stat().st_size < 400
    assert not (tmp_path / f"audit.jsonl.{audit_mod.KEEP_ROTATED + 1}").exists()


def test_an_expired_approval_is_reported_as_expired(world):
    broker, _, _, clock, _ = world
    out = broker.request({"kind": "action", "target": "vps.restart_web"}, "voice")
    clock.now += 121
    view = broker.wait_status(out["id"], 0)
    assert view["state"] == st.EXPIRED and "expired" in view["say"]


# -- tier C: fingerprint approval -------------------------------------------------

class FakePasskeys:
    """Stands in for the phone: verify succeeds only for the purpose it was asked for."""

    def __init__(self, registered: bool = True) -> None:
        self.keys = ["k1"] if registered else []
        self.issued: list[str] = []
        self.fail = False

    def registered(self) -> list[str]:
        return self.keys

    def options_for(self, purpose: str) -> dict[str, Any]:
        self.issued.append(purpose)
        return {"challenge": "c", "allowCredentials": [{"id": "k1", "type": "public-key"}]}

    def verify(self, purpose: str, credential: dict[str, Any]) -> None:
        if self.fail or purpose not in self.issued or credential.get("for") != purpose:
            raise ValueError("The passkey's answer didn't check out.")


@pytest.fixture
def fingerprint_world(world):
    broker, runner, notifier, clock, tmp = world
    broker.passkeys = FakePasskeys()
    return broker, runner, notifier, clock, tmp


def test_tier_c_waits_for_a_fingerprint_not_a_tap(fingerprint_world):
    broker, runner, notifier, *_ = fingerprint_world
    out = broker.request({"kind": "action", "target": "deploy.demoapp"}, "voice")
    assert out["state"] == st.PENDING and "fingerprint" in out["say"]
    token = notifier.sent[0][1]
    tap = broker.decide(out["id"], token, "approve")
    assert tap["ok"] is False and "fingerprint" in tap["reason"] and not runner.calls


def test_a_fingerprint_for_this_request_runs_it_once(fingerprint_world):
    broker, runner, notifier, *_ = fingerprint_world
    out = broker.request({"kind": "free", "target": "vps_exec", "command": "systemctl status caddy"}, "voice")
    token = notifier.sent[0][1]
    details = broker.tier_c_details(out["id"], token)
    assert details["ok"] and "systemctl status caddy" in details["details"]
    options = broker.tier_c_options(out["id"], token)
    purpose = broker.passkeys.issued[-1]
    assert options["ok"] and out["id"] in purpose
    assert broker.tier_c_confirm(out["id"], token, {"for": purpose})["ok"] is True
    assert broker.tier_c_confirm(out["id"], token, {"for": purpose})["ok"] is False
    assert wait_settled(broker, out["id"])["state"] == st.DONE and len(runner.calls) == 1


def test_a_tap_after_the_fingerprint_runs_nothing_more(fingerprint_world):
    broker, runner, notifier, *_ = fingerprint_world
    out = broker.request({"kind": "action", "target": "deploy.demoapp"}, "voice")
    token = notifier.sent[0][1]
    broker.tier_c_options(out["id"], token)
    assert broker.tier_c_confirm(out["id"], token, {"for": broker.passkeys.issued[-1]})["ok"] is True
    again = broker.decide(out["id"], token, "approve")
    assert again["ok"] is True and again["reason"] == "already approved"
    assert wait_settled(broker, out["id"])["state"] == st.DONE and len(runner.calls) == 1


def test_a_fingerprint_for_something_else_does_not_count(fingerprint_world):
    broker, runner, notifier, *_ = fingerprint_world
    first = broker.request({"kind": "action", "target": "deploy.demoapp"}, "voice")
    second = broker.request({"kind": "free", "target": "vps_exec", "command": "rm -rf /tmp/x"}, "voice")
    broker.tier_c_options(first["id"], notifier.sent[0][1])
    first_purpose = broker.passkeys.issued[-1]
    answer = broker.tier_c_confirm(second["id"], notifier.sent[1][1], {"for": first_purpose})
    assert answer["ok"] is False and not runner.calls


def test_the_fingerprint_page_needs_the_right_token_and_a_live_request(fingerprint_world):
    broker, runner, notifier, clock, _ = fingerprint_world
    out = broker.request({"kind": "action", "target": "deploy.demoapp"}, "voice")
    assert broker.tier_c_details(out["id"], "wrong")["ok"] is False
    clock.now += 121
    assert "expired" in broker.tier_c_options(out["id"], notifier.sent[0][1])["reason"]
    assert not runner.calls


def test_a_fingerprint_request_is_not_a_one_tap_request(fingerprint_world):
    broker, runner, notifier, *_ = fingerprint_world
    out = broker.request({"kind": "action", "target": "deploy.demoapp"}, "voice")
    token = notifier.sent[0][1]
    http = ThreadingHTTPServer(("127.0.0.1", 0), decide_handler(broker))
    threading.Thread(target=http.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{http.server_address[1]}"
    try:
        for path, body in ((f"/b/{out['id']}/details", {"token": token}),
                           ("/decide", {"id": out["id"], "token": token, "decision": "approve"})):
            req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
                                         headers={"Content-Type": "application/json"})
            with pytest.raises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(req, timeout=5)
            assert err.value.code == 403, path
    finally:
        http.shutdown()
    assert broker.review_details(out["id"], token)["ok"] is False
    assert broker.store.get(out["id"])["state"] == st.PENDING and not runner.calls


def test_tier_c_is_refused_until_a_passkey_is_registered(world):
    broker, runner, notifier, *_ = world
    broker.passkeys = FakePasskeys(registered=False)
    out = broker.request({"kind": "action", "target": "deploy.demoapp"}, "voice")
    assert out["state"] == st.REFUSED and "no passkey" in out["say"] and not notifier.sent


def test_the_tier_c_notification_opens_the_page_with_the_token_in_the_fragment():
    from voice_broker.notify import message
    approval = {"id": "a" * 32, "kind": "free", "target": "vps_exec", "tier": "C"}
    msg = message("t", "http://192.0.2.1:8790", approval, "TOKEN", "details", "https://host.example.org:8443")
    view, deny = msg["actions"]
    assert view["action"] == "view" and view["url"] == f"https://host.example.org:8443/c/{'a' * 32}#TOKEN"
    assert deny["action"] == "http" and json.loads(deny["body"])["decision"] == "deny"
    assert "Fingerprint" in msg["title"]


def test_the_pages_are_locked_down_and_carry_no_secret(world):
    broker, _, notifier, *_ = world
    broker.passkeys = FakePasskeys()
    out = broker.request({"kind": "action", "target": "deploy.demoapp"}, "voice")
    http = ThreadingHTTPServer(("127.0.0.1", 0), decide_handler(broker))
    threading.Thread(target=http.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{http.server_address[1]}"
    try:
        page = urllib.request.urlopen(f"{base}/c/{out['id']}", timeout=5)
        assert "frame-ancestors 'none'" in page.headers["Content-Security-Policy"]
        assert page.headers["Cache-Control"] == "no-store" and notifier.sent[0][1] not in page.read().decode()
        script = urllib.request.urlopen(f"{base}/static/broker.js", timeout=5).read().decode()
        assert "location.hash" in script and "history.replaceState" in script
        req = urllib.request.Request(f"{base}/c/{out['id']}/details", data=b'{"token":"bad"}', method="POST",
                                     headers={"Content-Type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(req, timeout=5)
        assert err.value.code == 403
    finally:
        http.shutdown()


def test_passkey_enrolment_links_and_challenges_are_single_use(tmp_path):
    import base64
    from voice_broker.passkey import PasskeyError, Passkeys
    keys = Passkeys(tmp_path / "p.db", "host.example.org", "https://host.example.org:8443")
    with pytest.raises(PasskeyError):
        keys.options_for("approve:x")  # nothing registered yet
    token = keys.new_enrolment()
    assert keys.enrolment_options(token)["rp"]["id"] == "host.example.org"
    with pytest.raises(PasskeyError):
        keys.enrolment_options("not-a-token")
    keys._db.execute("INSERT INTO challenges VALUES('ch1','approve:a',?)", (time.time() + 60,))
    client = base64.urlsafe_b64encode(json.dumps({"challenge": "ch1"}).encode()).decode().rstrip("=")
    cred = {"id": "k", "response": {"clientDataJSON": client}}
    with pytest.raises(PasskeyError, match="something else"):
        keys.verify("approve:b", cred)  # wrong purpose; the challenge is now used up
    with pytest.raises(PasskeyError, match="something else"):
        keys.verify("approve:a", cred)  # used once, whatever came of it
