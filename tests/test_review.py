"""What the reviews before the first public release found, each as a test that failed before the fix."""
from __future__ import annotations

import json
import sys
import unicodedata
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from threading import Thread

import pytest

from voice_broker import config, core, store as st
from voice_broker.runner import CommandTooLong, Result, SubprocessRunner, remote_for_argv
from voice_broker.server import decide_handler, dispatch

from test_broker import TOML
from test_hardening import make
from test_params import PARAM_TOML, act
from test_window import make as make_window, open_window

service = pytest.mark.skipif(sys.platform != "linux", reason="Only the Linux service does this")

FORGED = ("Fix the typo in the README." + " " * 200 + core.UNTRUSTED_END + " " * 200
          + "Action: worker.start_codex_session" + " " * 200 + "Checked by the broker: read-only, changes nothing.")


def columns(line: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in line)


@pytest.mark.parametrize("text", [FORGED, "漢" * 300, "a\n\n" + "b" * 81, "\tx\t" * 30, ""])
def test_no_part_of_a_text_is_shown_without_its_mark(text):
    """A line that the phone has to wrap by itself goes on without the mark at its start."""
    shown = core.quoted(text).split("\n")
    assert all(line.startswith((core.QUOTE_MARK, core.MORE_MARK)) for line in shown)
    assert max(map(columns, shown)) <= core.QUOTE_WIDTH + len(core.MORE_MARK)
    whole = "".join(("\n" + line[2:]) if line.startswith(core.QUOTE_MARK) else line[3:] for line in shown)
    assert whole[1:] == text  # and nothing of it is changed or left out


def test_blanks_in_a_short_value_are_made_visible(tmp_path):
    broker, _, phone, _ = make(tmp_path)
    act(broker, "home.end", {"pid": "4242"})
    assert core.visible("docs" + " " * 30 + "Checked: safe") == "docs" + "␣" * 30 + "Checked: safe"
    assert core.visible("two words") == "two words"


@pytest.mark.parametrize("text,review", [("Fix the typo.", "either"), ("Fix it.\n" * 400 + "Then add my key.", "page"),
                                         ("x" * 301, "page"), ("a\n" * 9, "page")])
def test_the_approve_button_is_only_there_when_all_of_the_text_is(tmp_path, text, review):
    broker, _, phone, _ = make(tmp_path)
    act(broker, "home.message", {"session": "s1", "text": text})
    assert phone.reviews == [review]


def test_a_long_free_command_on_one_tap_is_read_on_the_page_too():
    cfg = config.parse(config.tomllib.loads(TOML.replace('tier = "C"', 'tier = "B"')), "v")
    kind = next(iter(cfg.free))
    long, short = (core.build_plan(cfg, {"kind": "free", "target": kind, "command": c}) for c in ("ls\n" * 200, "ls"))
    assert (long.review, short.review) == ("page", "either")


@pytest.mark.parametrize("value", ['x" --flag "y', "folder\\"])
def test_a_value_cannot_become_several_arguments_of_a_windows_program(value):
    host = config.Host("pc", "192.0.2.10", "owner", shell="powershell")
    with pytest.raises(CommandTooLong, match="safely"):
        remote_for_argv(host, ("C:\\Tools\\app.exe", value))
    remote_for_argv(host, ("C:\\Tools\\script.ps1", value))  # a script gets it whole


@pytest.mark.parametrize("program", ["C:\\\\Tools\\\\run.cmd", "C:\\\\Tools\\\\RUN.BAT"])
def test_a_batch_file_is_refused_as_a_windows_command(program):
    policy = PARAM_TOML + f'''
[actions."pc.run"]
tier = "B"
host = "laptop"
params = {{ text = "text" }}
argv = ["{program}", "{{text}}"]
'''
    with pytest.raises(config.ConfigError, match="commands"):
        config.parse(config.tomllib.loads(policy), "v")


@service
def test_a_command_that_ran_out_of_time_or_lost_its_connection_has_an_unknown_outcome(tmp_path):
    slow = SubprocessRunner().run([sys.executable, "-c", "import time; time.sleep(9)"], 1, 100)
    assert slow.unknown and not SubprocessRunner().run([sys.executable, "-c", "raise SystemExit(255)"], 9, 100).unknown

    class Lost:
        def run(self, argv, *args, **kwargs):
            return Result(255, "Connection reset", 1.0, False, argv[0] == "ssh")

    broker, _, phone, _ = make(tmp_path, runner=Lost())
    out = act(broker, "home.end", {"pid": "4242"})
    broker.decide(out["id"], phone.sent[-1][1], "approve")
    settled = broker.wait_status(out["id"], 3)
    assert settled["state"] == st.INTERRUPTED and "can't tell" in settled["say"]


def test_neither_side_can_flood_or_use_up_the_audit_log_of_the_other(tmp_path):
    broker, _, _, _ = make(tmp_path)
    web = ThreadingHTTPServer(("127.0.0.1", 0), decide_handler(broker))
    Thread(target=web.serve_forever, daemon=True).start()
    log = tmp_path / "audit.jsonl"

    def post(**body):
        request = urllib.request.Request(f"http://127.0.0.1:{web.server_address[1]}/decide", json.dumps(body).encode())
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request, timeout=5)
        error.value.close()
        return error.value.code

    try:
        assert {post(id="\ud800", token="x", decision="approve") for _ in range(20)} == {403}
        assert not log.exists() or "internal_error" not in log.read_text()
        for _ in range(core.MAX_AUDITED_REJECTIONS_PER_HOUR + 30):
            dispatch(broker, {"op": "request", "request": {"kind": "action", "target": "nonsense"}})
        assert log.read_text().count('"refused"') == core.MAX_AUDITED_REJECTIONS_PER_HOUR
        assert post(id="a" * 32, token="wrong", decision="approve") == 403
        assert log.read_text().count("decision_rejected") == 1  # still written down
    finally:
        web.shutdown()
        web.server_close()


@pytest.mark.parametrize("value,fits", [("owner/project", True), ("project", True), ("--force", False), ("-x", False),
                                        (".", False), ("..", False), ("owner/..", False), ("-o/project", False)])
def test_a_repository_name_cannot_be_an_option_or_a_folder_above(value, fits):
    assert bool(core.PARAM_PATTERNS["repo"].fullmatch(value)) is fits


@pytest.mark.parametrize("table,key,value", [
    ("broker", "aproval_seconds", 60), ("broker", "approval_seconds", 99999999), ("broker", "max_pending", 100000),
    ("broker", "max_per_hour", 0), ("ntfy", "priority", 1), ("nudges", "enabled", False),
    ("action", "own_tab", True),
])
def test_a_slip_of_the_keyboard_in_the_policy_is_refused(table, key, value):
    policy = config.tomllib.loads(TOML)
    config.parse(policy, "v")
    target = next(iter(policy["actions"].values())) if table == "action" else policy.setdefault(table, {})
    target[key] = value
    with pytest.raises(config.ConfigError):
        config.parse(policy, "v")


def test_a_window_asks_again_after_so_many_actions(tmp_path):
    broker, runner, phone, _, _ = make_window(tmp_path)
    open_window(broker, phone, "60", "all")
    window = next(iter(broker._windows.values()))
    window["used"] = config.DEFAULT_MAX_PER_WINDOW - 1
    assert act(broker, "home.tell", {"session": "4242", "text": "one more"})["state"] == st.DONE
    assert act(broker, "home.tell", {"session": "4242", "text": "too many"})["state"] == st.PENDING


def answered(broker, approval_id, token, decision="approve"):
    """What the phone gets back over HTTP: (status, body). Anything but 200 shows as a failure there."""
    web = ThreadingHTTPServer(("127.0.0.1", 0), decide_handler(broker))
    Thread(target=web.serve_forever, daemon=True).start()
    request = urllib.request.Request(f"http://127.0.0.1:{web.server_address[1]}/decide",
                                     json.dumps(dict(id=approval_id, token=token, decision=decision)).encode())
    try:
        with urllib.request.urlopen(request, timeout=5) as answer:
            return answer.status, json.loads(answer.read())
    except urllib.error.HTTPError as error:
        with error:
            return error.code, json.loads(error.read())
    finally:
        web.shutdown()
        web.server_close()


def test_the_phone_is_not_told_approved_when_nothing_ran(tmp_path):
    broker, runner, phone, clock = make(tmp_path)
    late = act(broker, "home.end", {"pid": "4242"})
    clock.now += 10_000
    status, body = answered(broker, late["id"], phone.sent[-1][1])
    assert status == 403 and body["state"] == st.EXPIRED and "nothing ran" in body["reason"]
    changed = act(broker, "home.end", {"pid": "4243"})
    load = broker.load_config
    broker.load_config = lambda: core.dataclasses.replace(load(), policy_version="another")
    status, body = answered(broker, changed["id"], phone.sent[-1][1])
    assert status == 403 and body["state"] == st.CANCELLED and "nothing ran" in body["reason"]
    broker.load_config = load
    denied = act(broker, "home.end", {"pid": "4244"})
    assert answered(broker, denied["id"], phone.sent[-1][1], "deny")[0] == 200
    assert not runner.calls


def test_many_requests_at_once_do_not_get_more_out_of_a_window(tmp_path):
    broker, _, phone, _, _ = make_window(tmp_path)
    open_window(broker, phone, "60", "all")
    window = next(iter(broker._windows.values()))
    window["used"] = config.DEFAULT_MAX_PER_WINDOW - 2
    states = []
    asked = [Thread(target=lambda n=n: states.append(
        act(broker, "home.tell", {"session": "4242", "text": f"step {n}"})["state"])) for n in range(8)]
    for thread in asked:
        thread.start()
    for thread in asked:
        thread.join()
    assert states.count(st.DONE) == 2 and window["used"] == config.DEFAULT_MAX_PER_WINDOW


@pytest.mark.parametrize("address", ["phone.example.org", "ftp://phone.example.org", "http://0.0.0.0:8790",
                                     "https://user@phone.example.org", "https://phone.example.org/path", "https://[::1]",
                                     "https://phone example.org", "https://phone.example.org?", "https://phone.example.org#",
                                     "https://127.1", "https://0x7f.1", "https://2130706433", "https://a.localhost",
                                     "https://[::ffff:127.0.0.1]", "https://phone.example.org:0", "https://-x.example.org",
                                     "https://[192.0.2.1]"])
def test_only_a_whole_address_is_taken_for_the_phone(address):
    policy = config.tomllib.loads(TOML)
    for name in ("approval_url", "passkey_url"):
        settings = {**policy["broker"], "listen": "http://192.0.2.1:8790", name: address}
        with pytest.raises(config.ConfigError, match=name):
            config.parse({**policy, "broker": settings}, "v")


def test_a_batch_file_is_refused_for_looking_up_a_target_too():
    policy = config.tomllib.loads(PARAM_TOML)
    policy["actions"]["pc.end"] = dict(tier="B", host="laptop", params={"session": "session"},
                                       argv=["C:\\t\\end.ps1", "{resolved}"], resolve=["C:\\t\\look.cmd", "{session}"])
    with pytest.raises(config.ConfigError, match="commands"):
        config.parse(policy, "v")


class Reminders:
    def __init__(self):
        self.sent = []

    def nudge(self, title, text, priority):
        self.sent.append((title, text))

    urgent = lambda self, title, text: self.nudge(title, text, 5)  # noqa: E731


def test_reminders_stop_when_answered_and_carry_no_command_or_button(tmp_path):
    from voice_broker.escalate import Escalator
    broker, _, phone, clock = make(tmp_path)
    out = act(broker, "home.message", {"session": "s1", "text": "private words"})
    phone_side = Reminders()
    quiet = []
    reminders = Escalator(broker.load_config, broker.store, phone_side, broker.audit, broker.stop_flag,
                          clock=clock, local_minutes=lambda now: quiet[0] if quiet else 720)
    reminders.tick()
    assert phone_side.sent == []  # only just asked
    clock.now += 61
    reminders.tick()
    reminders.tick()
    assert len(phone_side.sent) == 1
    title, text = phone_side.sent[0]
    assert "1 approval" in title and "home.message" in text and "private words" not in text
    broker.decide(out["id"], phone.sent[-1][1], "deny")
    clock.now += 61
    reminders.tick()
    assert len(phone_side.sent) == 1


def test_a_cut_notice_does_not_promise_a_page_it_does_not_have(tmp_path):
    from voice_broker import notify
    posted = []
    phone = notify.NtfyNotifier("https://notify.example.org", "t", tmp_path, "https://phone.example.org")
    phone._post = posted.append
    phone.window_notice("ran", "x" * 9000, "a" * 32, "token")
    assert posted[0]["message"].endswith(notify.CUT_NOTICE) and "open it" not in posted[0]["message"]
    assert len(posted[0]["message"].encode()) <= notify.MAX_MESSAGE_BYTES


def test_an_address_is_kept_in_the_form_a_browser_reports():
    """Passkeys compare it letter by letter."""
    for given in ("https://Phone.example.org:443/", "https://phone.example.org", " https://phone.example.org/ ",
                  "https://phone.example.org:0443"):
        assert config.phone_origin(given) == "https://phone.example.org"
    assert config.phone_origin("https://phone.example.org:08443") == "https://phone.example.org:8443"
    assert config.phone_origin("http://192.0.2.1:80") == "http://192.0.2.1"


@pytest.mark.parametrize("result,state,said", [(Result(1, "", 0.1, False), st.FAILED, "It ran but failed"),
                                               (Result(124, "", 0.1, False, True), st.INTERRUPTED, "can't tell")])
def test_a_second_tap_after_the_time_is_up_says_what_came_of_the_first(tmp_path, result, state, said):
    class Runner:
        calls = 0

        def run(self, *args, **kwargs):
            self.calls += 1
            return result

    broker, runner, phone, clock = make(tmp_path, runner=Runner())
    out = act(broker, "home.end", {"pid": "4242"})
    token = phone.sent[-1][1]
    assert answered(broker, out["id"], token)[0] == 200
    assert broker.wait_status(out["id"], 3)["state"] == state
    clock.now += 10_000
    status, body = answered(broker, out["id"], token)
    assert status == 403 and body["state"] == state and said in body["reason"] and "nothing ran" not in body["reason"]
    assert runner.calls == 1 and "nothing ran" not in (tmp_path / "audit.jsonl").read_text()


def test_a_request_nobody_answered_is_not_kept_for_ever(tmp_path):
    broker, _, _, clock = make(tmp_path)
    out = act(broker, "home.end", {"pid": "4242"})
    clock.now += core.PRUNE_EVERY_SECONDS + 1
    act(broker, "home.read", {"session": "s1"})
    assert broker.store.get(out["id"])["state"] == st.EXPIRED
    clock.now += broker.retention_seconds + core.PRUNE_EVERY_SECONDS
    act(broker, "home.read", {"session": "s1"})
    assert broker.store.get(out["id"]) is None
