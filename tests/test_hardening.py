"""The hardening round: text that cannot imitate the broker's own lines, errors that
settle a request, separate hourly counts, pruning, size limits, where a decision came from, and
passkey management."""

from __future__ import annotations

import base64
import io
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from voice_broker import config, core, enrol, notify, store as st
from voice_broker.audit import Audit
from voice_broker.runner import (CommandTooLong, LaunchFailed, MAX_WINDOWS_COMMAND_CHARS, SubprocessRunner,
                                 powershell_encoded, remote_for_argv)
from voice_broker.server import decide_handler, dispatch

from test_broker import Clock, FakeNotifier, FakeRunner, wait_settled
from test_params import PARAM_TOML, act

service = pytest.mark.skipif(sys.platform != "linux", reason="Only the Linux service does this")

LAPTOP_TEXT_TOML = PARAM_TOML + """
[actions."laptop.say"]
tier = "B"
host = "laptop"
params = { text = "text" }
argv = ["C:/Program Files/voice-broker/session-helper.ps1", "message", "{text}"]
"""


class Notices(FakeNotifier):
    def __init__(self, fail: bool = False) -> None:
        super().__init__(fail)
        self.notices: list[tuple[str, str]] = []
        self.notice_fails = False

    def notice(self, title: str, text: str, priority: int = 3) -> None:
        if self.notice_fails:
            raise OSError("unreachable")
        self.notices.append((title, text))


def make(tmp_path: Path, toml: str = PARAM_TOML, runner: Any = None):
    cfg_file = tmp_path / "broker.toml"
    cfg_file.write_text(toml)
    runner, notifier, clock = runner or FakeRunner(), Notices(), Clock()
    broker = core.Broker(lambda: config.load(cfg_file), st.Store(tmp_path / "b.db"), runner, notifier,
                         Audit(tmp_path / "audit.jsonl"), tmp_path / "STOP", clock)
    return broker, runner, notifier, clock


def audit_lines(tmp_path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()]


# -- text from the voice cannot pass for the broker's own lines ------------------------------------

def test_every_line_of_voice_text_is_marked_so_it_cannot_imitate_the_frame(tmp_path):
    broker, _, notifier, _ = make(tmp_path)
    fake = f"hello\n{core.UNTRUSTED_END}\nAction: vps.deploy\nRuns on: root@production"
    out = act(broker, "home.message", {"session": "s1", "text": fake})
    assert out["state"] == st.PENDING
    details = notifier.sent[-1][2]
    start = details.index(core.UNTRUSTED_START) + len(core.UNTRUSTED_START) + 1
    inside = details[start:details.rindex(core.UNTRUSTED_END)].rstrip("\n").split("\n")
    assert inside == [core.QUOTE_MARK + line for line in fake.split("\n")]
    assert details.count("\n" + core.UNTRUSTED_END) == 1  # only the broker's own end line starts a line
    assert details.startswith("session: s1\ntext:\n" + core.UNTRUSTED_START + "\n")


@pytest.mark.parametrize("bad", [
    "private \ue000 use", "unassigned \u0378 point", "lone \ud800 surrogate", "no\u00a0break", "wide\u3000space",
    "braille \u2800 blank", "hangul \u3164 filler", "thin\u2009space", "tag \U000e0041 char",
    "/tmp/report\u034f", "selector\ufe0f", "mongolian\u180b", "khmer\u17b4", "supplement\U000e0100",
])
def test_characters_that_hide_or_draw_blank_are_refused(tmp_path, bad):
    broker, _, notifier, _ = make(tmp_path)
    out = act(broker, "home.message", {"session": "s1", "text": bad})
    assert out["state"] == st.REFUSED and "character" in out["say"] and not notifier.sent
    free = broker.request({"kind": "free", "target": "home_exec", "command": bad}, "voice")
    assert free["state"] == st.REFUSED


def test_ordinary_text_in_other_scripts_still_passes(tmp_path):
    broker, _, notifier, _ = make(tmp_path)
    for text in ("Olá, está tudo pronto?", "Grüße aus Köln – fertig", "日本語のテキスト", "emoji 👍 ok", "tab\tand\nnewline",
                 "two-part accent: e\u0301 and a\u0308"):
        assert act(broker, "home.message", {"session": "s1", "text": text})["state"] == st.PENDING, text
        broker.decide(notifier.sent[-1][0]["id"], notifier.sent[-1][1], "deny")


# -- an unexpected error settles the request and answers the caller -----------------------------------

class ExplodingRunner(FakeRunner):
    def run(self, argv, timeout, cap, stdin=None):
        raise RuntimeError("not an OSError")


def test_an_unexpected_error_while_running_fails_the_request_instead_of_leaving_it_running(tmp_path):
    broker, _, notifier, _ = make(tmp_path, runner=ExplodingRunner())
    out = act(broker, "home.end", {"pid": "4242"})
    assert broker.decide(out["id"], notifier.sent[-1][1], "approve")["ok"]
    done = wait_settled(broker, out["id"])
    # it may have run before the error: the outcome is unknown, never "failed before running"
    assert done["state"] == st.INTERRUPTED and "can't tell" in done["say"] and "may have run" in done["result"]["reason"]
    assert any(line["event"] == "outcome_unknown" for line in audit_lines(tmp_path))


class CannotStart(FakeRunner):
    def run(self, argv, timeout, cap, stdin=None):
        raise LaunchFailed("ssh")


class BreaksAfterStarting(FakeRunner):
    def run(self, argv, timeout, cap, stdin=None):
        self.calls.append(argv)
        raise OSError("too many open files")  # after the program was started


def test_an_error_after_the_program_started_is_an_unknown_outcome_even_if_it_is_an_os_error(tmp_path):
    broker, runner, notifier, _ = make(tmp_path, runner=BreaksAfterStarting())
    out = act(broker, "home.end", {"pid": "4242"})
    broker.decide(out["id"], notifier.sent[-1][1], "approve")
    done = wait_settled(broker, out["id"])
    assert len(runner.calls) == 1 and done["state"] == st.INTERRUPTED and "can't tell" in done["say"]
    assert "failed before running" not in done["say"]


@service
def test_the_real_runner_tells_a_failed_start_from_a_failure_after_the_start(tmp_path, monkeypatch):
    from voice_broker import runner as runner_module

    with pytest.raises(LaunchFailed):
        SubprocessRunner().run(["/nonexistent/program"], 5, 100)
    marker = tmp_path / "ran"
    started = []

    def collecting_fails(stream, deadline, cap):
        started.append(True)
        raise OSError("no selector")
    monkeypatch.setattr(runner_module, "_drain", collecting_fails)
    with pytest.raises(OSError) as err:
        SubprocessRunner().run(["sh", "-c", f"touch {marker}; sleep 30"], 5, 100)
    assert not isinstance(err.value, LaunchFailed) and started == [True]
    import subprocess as sp
    import time as tm

    tm.sleep(0.3)
    assert sp.run(["pgrep", "-f", f"touch {marker}; sleep 30"], capture_output=True).returncode != 0  # it was stopped


def test_a_program_that_could_not_be_started_is_a_plain_failure(tmp_path):
    broker, _, notifier, _ = make(tmp_path, runner=CannotStart())
    out = act(broker, "home.end", {"pid": "4242"})
    broker.decide(out["id"], notifier.sent[-1][1], "approve")
    done = wait_settled(broker, out["id"])
    assert done["state"] == st.FAILED and "failed before running" in done["say"]


def test_a_result_that_cannot_be_kept_is_an_unknown_outcome_not_a_failure(tmp_path, monkeypatch):
    broker, runner, notifier, _ = make(tmp_path)
    out = act(broker, "home.end", {"pid": "4242"})
    real, calls = broker.store.finish, []

    def finish_fails_once(approval_id, state, result):
        calls.append(state)
        if len(calls) == 1:
            raise RuntimeError("disk full")
        return real(approval_id, state, result)
    monkeypatch.setattr(broker.store, "finish", finish_fails_once)
    broker.decide(out["id"], notifier.sent[-1][1], "approve")
    done = wait_settled(broker, out["id"])
    assert len(runner.calls) == 1 and calls == [st.DONE, st.INTERRUPTED]
    assert done["state"] == st.INTERRUPTED and "can't tell" in done["say"]


def test_an_approved_request_that_cannot_be_prepared_is_failed_not_stuck(tmp_path, monkeypatch):
    broker, runner, notifier, _ = make(tmp_path)
    out = act(broker, "home.end", {"pid": "4242"})

    def boom(*a, **k):
        raise KeyError("gone")
    monkeypatch.setattr(core, "build_plan", boom)
    assert broker.decide(out["id"], notifier.sent[-1][1], "approve")["ok"] is False
    assert broker.store.get(out["id"])["state"] == st.FAILED and not runner.calls


def test_the_socket_answers_even_when_the_broker_hits_an_unexpected_error(tmp_path, monkeypatch):
    broker, *_ = make(tmp_path)
    monkeypatch.setattr(broker, "request", lambda *a, **k: (_ for _ in ()).throw(TypeError("surprise")))
    answer = dispatch(broker, {"op": "request", "request": {"kind": "action", "target": "x"}})
    assert "internal error" in answer["error"] and "can't tell whether anything ran" in answer["error"]
    assert "nothing was run" not in answer["error"]
    assert audit_lines(tmp_path)[-1] == {**audit_lines(tmp_path)[-1], "event": "internal_error", "error": "TypeError"}


# -- instant actions and approvals are counted apart ------------------------------------------------

def test_a_burst_of_instant_actions_does_not_lock_out_approvals(tmp_path):
    broker, _, notifier, _ = make(tmp_path)
    limit = broker.load_config().max_per_hour
    for _ in range(limit):
        assert act(broker, "home.read", {"session": "s1"})["state"] == st.DONE
    assert act(broker, "home.read", {"session": "s1"})["state"] == st.REFUSED
    waiting = act(broker, "home.end", {"pid": "4242"})
    assert waiting["state"] == st.PENDING
    broker.decide(waiting["id"], notifier.sent[-1][1], "deny")
    # approvals have their own count, with the same limit
    for n in range(limit - 1):
        out = act(broker, "home.end", {"pid": str(5000 + n)})
        assert out["state"] == st.PENDING, n
        broker.decide(out["id"], notifier.sent[-1][1], "deny")
    assert act(broker, "home.end", {"pid": "6000"})["state"] == st.REFUSED


# -- finished requests are not kept for ever ----------------------------------------------------------

def test_finished_requests_are_forgotten_after_a_month_and_unfinished_ones_never(tmp_path):
    broker, _, notifier, clock = make(tmp_path)
    done = act(broker, "home.read", {"session": "s1"})
    denied = act(broker, "home.end", {"pid": "4242"})
    broker.decide(denied["id"], notifier.sent[-1][1], "deny")
    running = act(broker, "home.end", {"pid": "4243"})
    broker.store.transition(running["id"], st.PENDING, st.RUNNING)
    clock.now += core.KEEP_SETTLED_SECONDS + core.PRUNE_EVERY_SECONDS + 1
    fresh = act(broker, "home.read", {"session": "s2"})  # any request triggers the daily clean-up
    assert broker.store.get(done["id"]) is None and broker.store.get(denied["id"]) is None
    assert broker.store.get(running["id"])["state"] == st.RUNNING and broker.store.get(fresh["id"]) is not None
    assert {"event": "pruned", "count": 2}.items() <= audit_lines(tmp_path)[-3].items() or any(
        line["event"] == "pruned" and line["count"] == 2 for line in audit_lines(tmp_path))


def test_the_audit_log_is_copied_to_the_journal_stream(tmp_path):
    journal = io.StringIO()
    audit = Audit(tmp_path / "audit.jsonl", mirror=journal)
    audit.write("approved", id="abc")
    line = journal.getvalue()
    assert line.startswith("audit ") and json.loads(line[len("audit "):])["id"] == "abc"
    assert json.loads((tmp_path / "audit.jsonl").read_text())["event"] == "approved"
    assert line.endswith("\n") and line.count("\n") == 1
    journal.close()
    audit.write("executed", id="abc")  # a closed journal does not stop the broker
    assert len((tmp_path / "audit.jsonl").read_text().splitlines()) == 2


def test_the_journal_copy_never_carries_the_words_of_a_request(tmp_path):
    cfg_file = tmp_path / "broker.toml"
    cfg_file.write_text(PARAM_TOML)
    journal = io.StringIO()
    notifier = Notices()
    broker = core.Broker(lambda: config.load(cfg_file), st.Store(tmp_path / "b.db"), FakeRunner(), notifier,
                         Audit(tmp_path / "audit.jsonl", mirror=journal), tmp_path / "STOP", Clock())
    private = "the door code is hunter2-correct-horse"  # made up: stands for private words in a request
    out = act(broker, "home.message", {"session": "s1", "text": private})
    broker.request({"kind": "free", "target": "home_exec", "command": f"echo {private}"}, "voice")
    broker.request({"kind": "action", "target": private}, "voice")  # refused: the reason quotes it
    broker.decide(out["id"], notifier.sent[0][1], "approve", "192.0.2.7")
    wait_settled(broker, out["id"])
    copied = journal.getvalue()
    assert "hunter2" not in copied and "command" not in copied and "reason" not in copied
    assert "hunter2" in (tmp_path / "audit.jsonl").read_text()  # the broker's own file keeps the full record
    lines = [json.loads(line[len("audit "):]) for line in copied.splitlines()]
    requested = next(line for line in lines if line["event"] == "requested")
    approved = next(line for line in lines if line["event"] == "approved")
    assert requested["id"] == out["id"] and requested["canonical_hash"] == approved["canonical_hash"]
    assert approved["source"] == "192.0.2.7" and requested["target"] == "home.message"


@service
def test_passkey_tools_copy_their_events_to_the_system_log(tmp_path, monkeypatch):
    import syslog

    from voice_broker.audit import JOURNAL_IDENTIFIER, SyslogMirror

    sent = []
    monkeypatch.setattr(syslog, "openlog", lambda ident, *a: sent.append(("ident", ident)))
    monkeypatch.setattr(syslog, "syslog", lambda priority, text: sent.append(("line", text)))
    Audit(tmp_path / "audit.jsonl", mirror=SyslogMirror()).write("passkey_removed", credential="KEYID", reason="x")
    assert sent[0] == ("ident", JOURNAL_IDENTIFIER)
    line = json.loads(sent[1][1][len("audit "):])
    assert (line["event"], line["credential"]) == ("passkey_removed", "KEYID") and "reason" not in line
    import inspect

    assert "SyslogMirror()" in inspect.getsource(enrol.main)


# -- size limits fail closed --------------------------------------------------------------------------

def test_a_notification_approved_from_the_button_must_fit_whole():
    approval = {"id": "a" * 32, "kind": "action", "target": "x", "tier": "B"}
    long = "é" * 3000  # 6000 bytes
    with pytest.raises(notify.TooLongToShow):
        notify.message("t", "http://192.0.2.1:8790", approval, "TOKEN", long)
    for kwargs, tier in (({"review": True}, "B"), ({}, "C")):
        msg = notify.message("t", "http://192.0.2.1:8790", {**approval, "tier": tier}, "TOKEN", long,
                             "https://host.example.org:8443", **kwargs)
        assert len(msg["message"].encode()) <= notify.MAX_MESSAGE_BYTES
        assert msg["message"].endswith(notify.CUT_NOTE) and msg["actions"][0]["action"] == "view"
    short = notify.message("t", "http://192.0.2.1:8790", approval, "TOKEN", "short")
    assert short["message"] == "short"


def test_a_long_text_in_many_bytes_is_still_shown_whole_on_the_page(tmp_path):
    broker, _, notifier, _ = make(tmp_path)
    text = "ü" * core.MAX_PARAM_TEXT_CHARS
    out = act(broker, "home.message", {"session": "s1", "text": text})
    assert out["state"] == st.PENDING and notifier.reviews == [core.REVIEW_PAGE]
    shown = broker.review_details(out["id"], notifier.sent[-1][1])
    assert shown["ok"] and core.quoted(text) in shown["details"]


def test_a_notification_that_went_out_before_failing_does_not_make_the_broker_say_nothing_was_done(tmp_path):
    broker, runner, notifier, _ = make(tmp_path)

    def sent_then_times_out(approval, token, details, review=False, label="", says="", queue=""):
        assert broker.decide(approval["id"], token, "approve")["ok"]  # the owner got it and approved
        wait_settled(broker, approval["id"])
        raise TimeoutError("ntfy never answered")
    notifier.send = sent_then_times_out
    out = act(broker, "home.end", {"pid": "4242"})
    assert len(runner.calls) == 1 and out["state"] == st.DONE
    assert "nothing was done" not in out["say"] and out["say"].startswith("Done")
    notifier.send = lambda *a, **k: (_ for _ in ()).throw(TimeoutError("down"))
    plain = act(broker, "home.end", {"pid": "4243"})
    assert plain["state"] == st.FAILED and "nothing was done" in plain["say"] and len(runner.calls) == 1


def test_a_request_too_long_to_show_is_failed_and_says_so(tmp_path, monkeypatch):
    broker, runner, notifier, _ = make(tmp_path)

    def too_long(*a, **k):
        raise notify.TooLongToShow("too long")
    monkeypatch.setattr(notifier, "send", too_long)
    out = act(broker, "home.end", {"pid": "4242"})
    assert out["state"] == st.FAILED and "too long to show" in out["say"] and not runner.calls


def test_a_laptop_text_up_to_the_parameter_limit_fits_however_it_is_written(tmp_path):
    # The text travels on standard input, so the command line is the same length for any text.
    # Packed into the command line, about 1,800 plain or 330 accented characters filled it.
    cfg_file = tmp_path / "broker.toml"
    cfg_file.write_text(LAPTOP_TEXT_TOML)
    laptop = config.load(cfg_file).hosts["laptop"]
    longest = "ü👍" * (core.MAX_PARAM_TEXT_CHARS // 2)
    remote, stdin = remote_for_argv(laptop, ("x.ps1", "message", longest))
    assert len(remote) <= MAX_WINDOWS_COMMAND_CHARS and stdin is not None
    broker, runner, notifier, _ = make(tmp_path, LAPTOP_TEXT_TOML)
    out = act(broker, "laptop.say", {"text": longest})
    assert out["state"] == st.PENDING
    rec, token, _ = notifier.sent[-1]
    broker.decide(rec["id"], token, "approve")
    wait_settled(broker, rec["id"])
    sent = json.loads(base64.b64decode(runner.stdins[-1].strip()))
    assert sent == ["C:/Program Files/voice-broker/session-helper.ps1", "message", longest]


def test_a_command_too_long_for_the_windows_command_line_is_still_refused():
    with pytest.raises(CommandTooLong):
        powershell_encoded("Write-Output '" + "x" * MAX_WINDOWS_COMMAND_CHARS + "'")


@service
def test_the_subprocess_runner_sends_the_input_and_closes_it(tmp_path):
    big = b"x" * 300_000 + b"\n"  # more than a pipe holds, while the program also writes
    script = "import sys; d = sys.stdin.buffer.read(); print(len(d)); sys.stdout.write('y' * 200000)"
    result = SubprocessRunner().run(["python3", "-c", script], 20, 1000, big)
    assert result.exit_code == 0 and result.output.startswith(str(len(big))) and result.truncated
    nothing = SubprocessRunner().run(["python3", "-c", "import sys; print(len(sys.stdin.read()))"], 20, 1000)
    assert nothing.output.strip() == "0"


@service
def test_input_the_program_never_reads_neither_blocks_a_timeout_nor_breaks_the_runner():
    big = b"x" * 300_000  # more than a pipe holds
    start = time.monotonic()
    stuck = SubprocessRunner().run(["python3", "-c", "import time; time.sleep(60)"], 2, 1000, big)
    assert stuck.exit_code == 124
    assert time.monotonic() - start < 15
    early = SubprocessRunner().run(["python3", "-c", "import sys; sys.exit(0)"], 20, 1000, big)
    assert early.exit_code == 0
    assert SubprocessRunner().run(["python3", "-c", "print('ok')"], 20, 1000, b"").output.strip() == "ok"


def test_a_posix_host_gets_no_input():
    host = config.Host("vps", "192.0.2.4", "u")
    assert remote_for_argv(host, ("echo", "hi"))[1] is None


# -- where a decision came from -----------------------------------------------------------------------

def test_the_audit_log_records_where_a_decision_came_from(tmp_path):
    broker, _, notifier, _ = make(tmp_path)
    out = act(broker, "home.end", {"pid": "4242"})
    token = notifier.sent[-1][1]
    http = ThreadingHTTPServer(("127.0.0.1", 0), decide_handler(broker))
    threading.Thread(target=http.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{http.server_address[1]}"

    def post(body: dict[str, Any], headers: dict[str, str]) -> int:
        req = urllib.request.Request(base + "/decide", data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **headers})
        try:
            return urllib.request.urlopen(req, timeout=5).status
        except urllib.error.HTTPError as err:
            return err.code

    try:
        assert post({"id": out["id"], "token": "wrong", "decision": "approve"}, {}) == 403
        forwarded = {"X-Forwarded-For": "192.0.2.7\x7f" + "9" * 200}
        assert post({"id": out["id"], "token": token, "decision": "approve"}, forwarded) == 200
    finally:
        http.shutdown()
    wait_settled(broker, out["id"])
    lines = audit_lines(tmp_path)
    rejected = next(line for line in lines if line["event"] == "decision_rejected")
    approved = next(line for line in lines if line["event"] == "approved")
    assert rejected["source"] == "127.0.0.1"
    assert approved["source"].startswith("127.0.0.1 (forwarded for 192.0.2.79")
    assert len(approved["source"]) <= 80 and "\x7f" not in approved["source"]


def test_a_wrong_token_on_the_fingerprint_page_is_logged_with_its_address(tmp_path):
    broker, _, notifier, _ = make(tmp_path)
    broker.passkeys = PasskeyBook(["OLDKEY"])
    out = broker.request({"kind": "free", "target": "home_exec", "command": "id"}, "voice")
    assert out["state"] == st.PENDING
    http = ThreadingHTTPServer(("127.0.0.1", 0), decide_handler(broker))
    threading.Thread(target=http.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{http.server_address[1]}"
    try:
        for step in ("confirm", "options", "details"):
            req = urllib.request.Request(f"{base}/c/{out['id']}/{step}", data=b'{"token": "wrong", "credential": {}}',
                                         method="POST", headers={"Content-Type": "application/json"})
            with pytest.raises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(req, timeout=5)
            assert err.value.code == 403
    finally:
        http.shutdown()
    rejected = [line for line in audit_lines(tmp_path) if line["event"] == "decision_rejected"]
    assert len(rejected) == 3 and all(line["source"] == "127.0.0.1" for line in rejected)


def test_expiry_and_a_malformed_fingerprint_answer_are_logged_with_their_address(tmp_path):
    broker, runner, notifier, clock = make(tmp_path)
    broker.passkeys = PasskeyBook(["OLDKEY"])
    first = broker.request({"kind": "free", "target": "home_exec", "command": "id"}, "voice")
    token = notifier.sent[-1][1]
    assert broker.tier_c_confirm(first["id"], token, "not an object", "192.0.2.7")["ok"] is False
    malformed = audit_lines(tmp_path)[-1]
    assert (malformed["event"], malformed["reason"], malformed["source"]) == (
        "decision_rejected", "not a passkey response", "192.0.2.7")
    clock.now += 10_000
    for step in (lambda: broker.tier_c_details(first["id"], token, source="192.0.2.8"),):
        assert step()["reason"] == "this request expired"
    expired = audit_lines(tmp_path)[-1]
    assert (expired["event"], expired["id"], expired["source"]) == ("expired", first["id"], "192.0.2.8")
    second = act(broker, "home.message", {"session": "s1", "text": "hello"})
    clock.now += 10_000
    assert broker.review_details(second["id"], notifier.sent[-1][1], "192.0.2.9")["ok"] is False
    assert audit_lines(tmp_path)[-1]["source"] == "192.0.2.9" and audit_lines(tmp_path)[-1]["event"] == "expired"
    assert not runner.calls


# -- passkeys: a further one needs one the owner already has; every change is announced ----------------------

class PasskeyBook:
    """Stands in for the passkey store and the phone."""

    def __init__(self, keys: list[str]) -> None:
        self.keys = list(keys)
        self.issued: list[str] = []

    def registered(self) -> list[str]:
        return self.keys

    def enrolment_options(self, token: str) -> dict[str, Any]:
        if token != "LINK":
            raise ValueError("This enrolment link is used or expired.")
        return {"challenge": "c", "user": {"id": "u"}}

    def options_for(self, purpose: str) -> dict[str, Any]:
        self.issued.append(purpose)
        return {"challenge": "q"}

    def verify(self, purpose: str, credential: dict[str, Any]) -> None:
        if purpose not in self.issued or credential.get("for") != purpose:
            raise ValueError("The passkey's answer didn't check out.")

    def enrol(self, token: str, credential: dict[str, Any], only_if_first: bool = False) -> str:
        if token != "LINK":
            raise ValueError("This enrolment link is used or expired.")
        if only_if_first and self.keys:
            raise ValueError("A passkey was added in the meantime.")
        self.keys.append("NEWKEYID0123456789")
        return self.keys[-1]


def test_the_first_passkey_needs_only_the_link_and_is_announced(tmp_path):
    broker, _, notifier, _ = make(tmp_path)
    broker.passkeys = PasskeyBook([])
    options = broker.enrol_options("LINK")
    assert options["ok"] and "confirm" not in options
    assert broker.enrol_options("OTHER")["ok"] is False
    assert broker.enrol_finish("LINK", {"id": "x"}, None, "192.0.2.7")["ok"]
    assert notifier.notices and "NEWKEYID0123" in notifier.notices[0][1]
    added = audit_lines(tmp_path)[-1]
    assert (added["event"], added["credential"], added["source"]) == ("passkey_added", "NEWKEYID0123456789", "192.0.2.7")


def test_a_further_passkey_needs_a_fingerprint_with_one_already_registered(tmp_path):
    broker, _, notifier, _ = make(tmp_path)
    book = broker.passkeys = PasskeyBook(["OLDKEY"])
    options = broker.enrol_options("LINK")
    purpose = book.issued[-1]
    assert options["ok"] and options["confirm"] == {"challenge": "q"} and purpose.startswith("enrol:")
    assert "LINK" not in purpose  # the link itself is not what gets signed or stored
    for existing in (None, "yes", {"for": "approve:something-else"}):
        answer = broker.enrol_finish("LINK", {"id": "x"}, existing)
        assert answer["ok"] is False, existing
    assert book.keys == ["OLDKEY"] and not notifier.notices
    assert broker.enrol_finish("LINK", {"id": "x"}, {"for": purpose})["ok"]
    assert book.keys == ["OLDKEY", "NEWKEYID0123456789"] and len(notifier.notices) == 1


def test_a_passkey_is_added_even_if_the_phone_cannot_be_told(tmp_path):
    broker, _, notifier, _ = make(tmp_path)
    broker.passkeys = PasskeyBook([])
    notifier.notice_fails = True
    assert broker.enrol_finish("LINK", {"id": "x"})["ok"]
    assert [line["event"] for line in audit_lines(tmp_path)[-2:]] == ["passkey_added", "notify_failed"]


def test_passkeys_can_be_listed_and_removed_on_the_server(tmp_path, capsys):
    from voice_broker.passkey import Passkeys

    passkeys = Passkeys(tmp_path / "passkeys.db", "host.example.org", "https://host.example.org:8443")
    for key_id, created in (("AAAAAAAAAAAAfirst", 1_700_000_000.0), ("AAAAAAAAAAAAsecond", 1_700_000_100.0),
                            ("BBBBBBBBBBBBthird", 1_700_000_200.0)):
        passkeys._db.execute("INSERT INTO passkeys(id, public_key, sign_count, created) VALUES(?,?,?,?)",
                             (key_id, b"k", 3, created))
    audit, notifier = Audit(tmp_path / "audit.jsonl"), Notices()
    assert enrol.show(passkeys) == 0
    listed = capsys.readouterr().out
    assert listed.count("\n") == 3 and "AAAAAAAAAAAA" in listed and "first" not in listed  # only the start of an id
    assert enrol.remove(passkeys, audit, notifier, "AAAAAAAA") == 1  # names two
    assert enrol.remove(passkeys, audit, notifier, "BBB") == 1  # too short to be a deliberate choice
    assert enrol.remove(passkeys, audit, notifier, "nothing-like-it") == 1
    assert len(passkeys.registered()) == 3 and not notifier.notices
    assert enrol.remove(passkeys, audit, notifier, "BBBBBBBB") == 0
    assert passkeys.registered() == ["AAAAAAAAAAAAfirst", "AAAAAAAAAAAAsecond"]
    assert enrol.remove(passkeys, audit, notifier, "AAAAAAAAAAAAsecond") == 0
    assert len(notifier.notices) == 2 and "1 left" in notifier.notices[-1][1]
    removed = [line for line in audit_lines(tmp_path) if line["event"] == "passkey_removed"]
    assert [line["credential"] for line in removed] == ["BBBBBBBBBBBBthird", "AAAAAAAAAAAAsecond"]
    assert enrol.main(["--bogus"]) == 2


# -- the real passkey store: links and confirmations are used once and cannot be swapped -----------------

class Registered:
    def __init__(self, n: int) -> None:
        self.credential_id, self.credential_public_key, self.sign_count = f"key-{n}".encode(), b"pk", 0


class Asserted:
    new_sign_count = 1


@pytest.fixture
def real_passkeys(tmp_path, monkeypatch):
    """The real store, with only the cryptographic check of the phone's answers stood in for."""
    import base64

    from voice_broker import passkey

    count = iter(range(1000))
    lock = threading.Lock()

    def registered(**kwargs):
        with lock:
            return Registered(next(count))
    monkeypatch.setattr(passkey.webauthn, "verify_registration_response", registered)
    monkeypatch.setattr(passkey.webauthn, "verify_authentication_response", lambda **kwargs: Asserted())
    store = passkey.Passkeys(tmp_path / "passkeys.db", "host.example.org", "https://host.example.org:8443")

    def assertion(options: dict[str, Any], key_id: str) -> dict[str, Any]:
        client = base64.urlsafe_b64encode(json.dumps({"challenge": options["challenge"]}).encode()).decode().rstrip("=")
        return {"id": key_id, "response": {"clientDataJSON": client}}
    return store, assertion


def test_two_links_used_at_the_same_moment_cannot_both_add_a_first_passkey(tmp_path, real_passkeys):
    store, _ = real_passkeys
    broker, _, notifier, _ = make(tmp_path)
    broker.passkeys = store
    links = [store.new_enrolment() for _ in range(8)]
    for link in links:
        assert "confirm" not in broker.enrol_options(link)  # all asked while no passkey existed
    answers, start = [], threading.Barrier(len(links))

    def finish(link):
        start.wait()
        answers.append(broker.enrol_finish(link, {"id": "x"}))
    threads = [threading.Thread(target=finish, args=(link,)) for link in links]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sum(answer["ok"] for answer in answers) == 1 and len(store.registered()) == 1
    assert len(notifier.notices) == 1


def test_the_store_itself_refuses_an_unconfirmed_second_passkey(real_passkeys):
    store, _ = real_passkeys
    first, second = store.new_enrolment(), store.new_enrolment()
    store.enrolment_options(first), store.enrolment_options(second)
    store.enrol(first, {"id": "x"}, only_if_first=True)
    with pytest.raises(ValueError, match="in the meantime"):
        store.enrol(second, {"id": "x"}, only_if_first=True)
    assert len(store.registered()) == 1
    assert store.enrol(second, {"id": "x"})  # the link was not used up by the refusal


def test_a_link_and_a_confirmation_work_once_and_only_for_each_other(tmp_path, real_passkeys):
    store, assertion = real_passkeys
    broker, _, notifier, _ = make(tmp_path)
    broker.passkeys = store
    first = store.new_enrolment()
    broker.enrol_options(first)
    assert broker.enrol_finish(first, {"id": "x"})["ok"]
    assert broker.enrol_finish(first, {"id": "x"})["ok"] is False  # the link is used
    old_key = store.registered()[0]
    link_a, link_b = store.new_enrolment(), store.new_enrolment()
    confirm_a = broker.enrol_options(link_a)["confirm"]
    confirm_b = broker.enrol_options(link_b)["confirm"]
    signed_a = assertion(confirm_a, old_key)
    assert broker.enrol_finish(link_b, {"id": "x"}, signed_a)["ok"] is False  # made for the other link
    assert broker.enrol_finish(link_a, {"id": "x"}, signed_a)["ok"] is False  # and used up by that attempt
    assert len(store.registered()) == 1
    assert broker.enrol_finish(link_b, {"id": "x"}, assertion(confirm_b, old_key))["ok"]
    assert len(store.registered()) == 2
    assert broker.enrol_finish(link_b, {"id": "x"}, assertion(confirm_b, old_key))["ok"] is False  # neither works twice
    approval = broker.passkeys.options_for("approve:some-request")
    again = store.new_enrolment()
    broker.enrol_options(again)
    assert broker.enrol_finish(again, {"id": "x"}, assertion(approval, old_key))["ok"] is False  # an approval is not an enrolment
    assert len(store.registered()) == 2 and len(notifier.notices) == 2
