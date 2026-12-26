"""Timed windows (one approval, then no tap for a while), Approve in the notification for short
text, and reading a session's last answer in parts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from voice_broker import config, core, notify, store as st
from voice_broker.audit import Audit

from test_broker import Clock, wait_settled
from test_hardening import Notices, audit_lines
from test_params import LINE, PARAM_TOML, ResolvingRunner, act

WINDOW_TOML = PARAM_TOML + """
[actions."home.window"]
tier = "B"
window = ["home.tell", "home.stop", "laptop.start"]
max_minutes = 120
params = { minutes = "minutes", sessions = "sessions" }
description = "Drive sessions for a while."
"""


class Phone(Notices):
    def __init__(self) -> None:
        super().__init__()
        self.ran: list[tuple[str, str, str, str]] = []
        self.window_fails = False
        self.priorities: list[int] = []

    def window_notice(self, title: str, text: str, window_id: str, stop_token: str, priority: int = 2) -> None:
        if self.window_fails:
            raise OSError("unreachable")
        self.ran.append((title, text, window_id, stop_token))
        self.priorities.append(priority)


def make(tmp_path: Path, toml: str = WINDOW_TOML, line: str = LINE):
    cfg_file = tmp_path / "broker.toml"
    cfg_file.write_text(toml)
    runner, phone, clock = ResolvingRunner(line), Phone(), Clock()
    broker = core.Broker(lambda: config.load(cfg_file), st.Store(tmp_path / "b.db"), runner, phone,
                         Audit(tmp_path / "audit.jsonl"), tmp_path / "STOP", clock)
    return broker, runner, phone, clock, cfg_file


def open_window(broker, phone, minutes="60", sessions="all"):
    out = act(broker, "home.window", {"minutes": minutes, "sessions": sessions})
    assert out["state"] == st.PENDING, out
    approval, token, details = phone.sent[-1]
    assert broker.decide(approval["id"], token, "approve")["ok"]
    done = wait_settled(broker, approval["id"])
    assert done["state"] == st.DONE
    return done, details


def ran(runner) -> list[str]:
    """The commands that really ran (not the look-ups of which session is meant)."""
    return [call[-1] for call in runner.calls if " resolve " not in call[-1]]


# -- settings ---------------------------------------------------------------------------------------

def parse(extra: str) -> config.Config:
    import tomllib

    return config.parse(tomllib.loads(PARAM_TOML + extra), "v")


@pytest.mark.parametrize("extra,reason", [
    ('[actions."w"]\ntier = "A"\nwindow = ["home.tell"]\nparams = { minutes = "minutes", sessions = "sessions" }\n', "must be approved"),
    ('[actions."w"]\ntier = "B"\nwindow = ["home.read"]\nparams = { minutes = "minutes", sessions = "sessions" }\n', "only name tier B"),
    ('[actions."w"]\ntier = "B"\nwindow = ["nothing.like.it"]\nparams = { minutes = "minutes", sessions = "sessions" }\n', "only name tier B"),
    ('[actions."w"]\ntier = "B"\nwindow = []\nparams = { minutes = "minutes", sessions = "sessions" }\n', "non-empty list"),
    ('[actions."w"]\ntier = "B"\nwindow = ["home.tell"]\nparams = { minutes = "minutes" }\n', "params must be"),
    ('[actions."w"]\ntier = "B"\nwindow = ["home.tell"]\nargv = ["x"]\nparams = { minutes = "minutes", sessions = "sessions" }\n', "takes only"),
    ('[actions."w"]\ntier = "B"\nwindow = ["home.tell"]\nmax_minutes = 9999\nparams = { minutes = "minutes", sessions = "sessions" }\n', "max_minutes"),
    ('[actions."w"]\ntier = "B"\nwindow = ["w2"]\nparams = { minutes = "minutes", sessions = "sessions" }\n'
     '[actions."w2"]\ntier = "B"\nwindow = ["home.tell"]\nparams = { minutes = "minutes", sessions = "sessions" }\n', "only name tier B"),
])
def test_window_settings_are_checked(extra, reason):
    with pytest.raises(config.ConfigError, match=reason):
        parse(extra)


def test_a_fingerprint_action_can_never_be_put_in_a_window():
    extra = ('[actions."deploy"]\ntier = "C"\nargv = ["deploy"]\n'
             '[actions."w"]\ntier = "B"\nwindow = ["deploy"]\nparams = { minutes = "minutes", sessions = "sessions" }\n')
    with pytest.raises(config.ConfigError, match="only name tier B"):
        parse(extra)


# -- opening a window --------------------------------------------------------------------------------

def test_the_request_for_a_window_says_what_it_opens_and_runs_nothing(tmp_path):
    broker, runner, phone, _, _ = make(tmp_path)
    done, details = open_window(broker, phone, "45", "sample-b9, Other One")
    # how long and for whom come first, before anything the settings file says
    assert details.startswith("WINDOW of 45 minutes, for only these sessions: other one, sample-b9.\n")
    assert "WITHOUT a further tap" in details and "home.tell" in details and "home.stop" in details
    assert "can start or reopen a session, a new one under one of these names counts too" in details
    assert phone.reviews[-1] == ""  # an ordinary Approve button: nothing in it is free text
    assert "open for 45 minutes" in done["result"]["output"] and not runner.calls
    opened = [line for line in audit_lines(tmp_path) if line["event"] == "window_opened"]
    assert len(opened) == 1 and opened[0]["count"] == 45
    all_details = open_window(broker, phone, "5", "all")[1]
    assert all_details.startswith("WINDOW of 5 minutes, for ALL of your managed agent sessions")
    assert "starting a new session under" not in all_details


@pytest.mark.parametrize("params,reason", [
    ({"minutes": "121", "sessions": "all"}, "at most 120 minutes"),
    ({"minutes": "0", "sessions": "all"}, "not a valid minutes"),
    ({"minutes": "60", "sessions": "all; rm -rf"}, "not a valid sessions"),
    ({"minutes": "60", "sessions": ""}, "not a valid sessions"),
    ({"minutes": "60"}, "needs exactly"),
])
def test_a_window_that_is_too_long_or_oddly_scoped_is_refused(tmp_path, params, reason):
    broker, _, phone, _, _ = make(tmp_path)
    out = act(broker, "home.window", params)
    assert out["state"] == st.REFUSED and reason in out["say"] and not phone.sent


def test_a_denied_or_unanswered_window_opens_nothing(tmp_path):
    broker, runner, phone, clock, _ = make(tmp_path)
    out = act(broker, "home.window", {"minutes": "60", "sessions": "all"})
    broker.decide(out["id"], phone.sent[-1][1], "deny")
    assert act(broker, "home.tell", {"session": "4242", "text": "hi"})["state"] == st.PENDING
    out = act(broker, "home.window", {"minutes": "60", "sessions": "all"})
    clock.now += 10_000
    assert broker.decide(out["id"], phone.sent[-1][1], "approve")["state"] == st.EXPIRED
    assert act(broker, "home.tell", {"session": "4242", "text": "hi again"})["state"] == st.PENDING
    assert not ran(runner) and not phone.ran


# -- inside a window ------------------------------------------------------------------------------------

def test_inside_the_window_a_covered_action_runs_at_once_and_is_shown_with_a_stop_button(tmp_path):
    broker, runner, phone, _, _ = make(tmp_path)
    open_window(broker, phone)
    before = len(phone.sent)
    out = act(broker, "home.tell", {"session": "4242", "text": "carry on with step two"})
    assert out["state"] == st.DONE and len(phone.sent) == before  # no approval was asked for
    assert len(ran(runner)) == 1 and ran(runner)[0].endswith("'carry on with step two'")
    title, text, window_id, stop = phone.ran[-1]
    assert "Requested in your window (60 min left): home.tell" == title
    assert text.startswith(f"Target, as found on that machine just now: {LINE}\nsession: 4242\ntext:\n"
                           + core.UNTRUSTED_START + "\n> carry on with step two")
    used = [line for line in audit_lines(tmp_path) if line["event"] == "window_used"]
    assert len(used) == 1 and used[0]["id"] == out["id"] and used[0]["window"] == window_id


def test_the_window_covers_only_its_actions(tmp_path):
    broker, runner, phone, _, _ = make(tmp_path)
    open_window(broker, phone)
    assert act(broker, "home.message", {"session": "s1", "text": "not in the list"})["state"] == st.PENDING
    assert act(broker, "home.end", {"pid": "4242"})["state"] == st.PENDING
    free = broker.request({"kind": "free", "target": "home_exec", "command": "id"}, "voice")
    assert free["state"] in (st.PENDING, st.REFUSED) and not ran(runner) and not phone.ran


def test_a_window_for_named_sessions_goes_by_the_session_found_on_the_machine(tmp_path):
    broker, runner, phone, _, _ = make(tmp_path)  # the machine says: pid 4242 is "sample-b9"
    open_window(broker, phone, "60", "Sample-B9")
    assert act(broker, "home.tell", {"session": "4242", "text": "by pid"})["state"] == st.DONE
    assert act(broker, "home.tell", {"session": "sample", "text": "by part of its name"})["state"] == st.DONE
    other, other_runner, other_phone, _, _ = make(tmp_path / "x" if (tmp_path / "x").mkdir() is None else tmp_path,
                                                  line="77:1 | other-session | /home/owner/Projects/sample")
    open_window(other, other_phone, "60", "sample-b9")
    # the caller says "sample-b9", but the machine finds another session: not covered
    out = act(other, "home.tell", {"session": "sample-b9", "text": "wrong session"})
    assert out["state"] == st.PENDING and not ran(other_runner) and not other_phone.ran


def test_a_new_session_is_covered_by_its_name_or_by_all(tmp_path):
    broker, runner, phone, _, _ = make(tmp_path)
    open_window(broker, phone, "60", "draft-notes")
    assert act(broker, "laptop.start", {"folder": "C:/Users/owner/GitHub/x", "name": "Draft-Notes"})["state"] == st.DONE
    assert act(broker, "laptop.start", {"folder": "C:/Users/owner/GitHub/x", "name": "another"})["state"] == st.PENDING


def test_a_named_window_does_not_cover_an_action_on_no_particular_session(tmp_path):
    toml = WINDOW_TOML.replace('window = ["home.tell", "home.stop", "laptop.start"]', 'window = ["home.tell", "home.end"]')
    broker, runner, phone, _, _ = make(tmp_path, toml)
    open_window(broker, phone, "60", "sample-b9")
    assert act(broker, "home.end", {"pid": "4242"})["state"] == st.PENDING  # it names a pid, not a session
    open_window(broker, phone, "60", "all")
    assert act(broker, "home.end", {"pid": "4243"})["state"] == st.DONE


def test_the_window_ends_by_itself(tmp_path):
    broker, runner, phone, clock, _ = make(tmp_path)
    open_window(broker, phone, "30")
    clock.now += 29 * 60
    assert act(broker, "home.tell", {"session": "4242", "text": "still open"})["state"] == st.DONE
    assert "(1 min left)" in phone.ran[-1][0]
    clock.now += 61
    assert act(broker, "home.tell", {"session": "4242", "text": "too late"})["state"] == st.PENDING
    assert len(ran(runner)) == 1


def test_the_stop_button_closes_the_window_at_once(tmp_path):
    broker, runner, phone, _, _ = make(tmp_path)
    open_window(broker, phone)
    act(broker, "home.tell", {"session": "4242", "text": "one"})
    _, _, window_id, stop = phone.ran[-1]
    assert broker.decide(window_id, "wrong", "stop")["ok"] is False
    assert broker.decide("0" * 32, stop, "stop")["ok"] is False
    assert act(broker, "home.tell", {"session": "4242", "text": "two"})["state"] == st.DONE  # still open
    assert broker.decide(window_id, stop, "stop", "192.0.2.7") == {"ok": True, "state": "closed"}
    assert act(broker, "home.tell", {"session": "4242", "text": "three"})["state"] == st.PENDING
    assert broker.decide(window_id, stop, "stop")["ok"] is False  # it is gone
    closed = [line for line in audit_lines(tmp_path) if line["event"] == "window_closed"]
    assert len(closed) == 1 and closed[0]["source"] == "192.0.2.7" and len(ran(runner)) == 2


def test_the_stop_token_does_not_approve_anything_and_an_approval_token_does_not_stop(tmp_path):
    broker, runner, phone, _, _ = make(tmp_path)
    open_window(broker, phone, "60", "nobody-here")
    waiting = act(broker, "home.tell", {"session": "4242", "text": "needs a tap"})
    approval_token = phone.sent[-1][1]
    assert waiting["state"] == st.PENDING
    assert broker.decide(waiting["id"], approval_token, "stop")["ok"] is False
    assert broker.store.get(waiting["id"])["state"] == st.PENDING and not ran(runner)


def test_what_cannot_be_shown_on_the_phone_does_not_run(tmp_path):
    broker, runner, phone, _, _ = make(tmp_path)
    open_window(broker, phone)
    phone.window_fails = True
    out = act(broker, "home.tell", {"session": "4242", "text": "unseen"})
    assert out["state"] == st.FAILED and "was not done" in out["say"] and not ran(runner)


def test_the_kill_switch_changed_settings_and_a_restart_all_close_windows(tmp_path):
    broker, runner, phone, _, cfg_file = make(tmp_path)
    open_window(broker, phone)
    (tmp_path / "STOP").write_text("")
    assert act(broker, "home.tell", {"session": "4242", "text": "stopped"})["state"] != st.DONE
    (tmp_path / "STOP").unlink()
    # the kill switch closed the window for good: taking the flag away does not bring it back
    assert act(broker, "home.tell", {"session": "4242", "text": "not open again"})["state"] == st.PENDING
    assert not ran(runner)
    closed = [line for line in audit_lines(tmp_path) if line["event"] == "window_closed"]
    assert len(closed) == 1
    broker.decide(phone.sent[-1][0]["id"], phone.sent[-1][1], "deny")
    open_window(broker, phone)
    assert act(broker, "home.tell", {"session": "4242", "text": "a fresh window"})["state"] == st.DONE
    cfg_file.write_text(WINDOW_TOML + "\n# changed\n")
    assert act(broker, "home.tell", {"session": "4242", "text": "new settings"})["state"] == st.PENDING
    again = core.Broker(broker.load_config, st.Store(tmp_path / "b.db"), runner, phone,
                        Audit(tmp_path / "audit.jsonl"), tmp_path / "STOP", broker.clock)
    open_window(again, phone)
    restarted = core.Broker(broker.load_config, st.Store(tmp_path / "b.db"), runner, phone,
                            Audit(tmp_path / "audit.jsonl"), tmp_path / "STOP", broker.clock)
    assert act(restarted, "home.tell", {"session": "4242", "text": "after restart"})["state"] == st.PENDING


def test_a_window_cannot_be_opened_from_inside_a_window(tmp_path):
    broker, _, phone, _, _ = make(tmp_path)
    open_window(broker, phone)
    assert act(broker, "home.window", {"minutes": "120", "sessions": "all"})["state"] == st.PENDING


def test_windowed_actions_are_counted_so_a_window_is_not_a_way_around_the_hourly_cap(tmp_path):
    broker, runner, phone, _, _ = make(tmp_path)
    open_window(broker, phone)
    limit = broker.load_config().max_per_hour
    states = [act(broker, "home.tell", {"session": "4242", "text": f"message {n}"})["state"] for n in range(limit + 2)]
    assert states.count(st.DONE) == limit and states[-1] == st.REFUSED


# -- Approve in the notification for short text -------------------------------------------------------------

def test_only_short_text_can_be_approved_in_the_notification_itself(tmp_path):
    # a phone shows the start of a long notification and puts Approve below it
    broker, _, phone, _, _ = make(tmp_path)
    for target, params in (("home.tell", {"session": "4242", "text": "Thanks, that is all."}),
                           ("home.tell", {"session": "4242", "text": "x" * 1500}),
                           ("home.tell", {"session": "4242", "text": "\n".join("line" for _ in range(40))}),
                           ("home.stop", {"session": "4242"})):
        out = act(broker, target, params)
        broker.decide(out["id"], phone.sent[-1][1], "deny")  # so the next one is not held back by the waiting ones
    assert phone.reviews == [core.REVIEW_EITHER, core.REVIEW_PAGE, core.REVIEW_PAGE, ""]
    approval = {"id": "a" * 32, "kind": "action", "target": "home.tell", "tier": "B"}
    both = notify.message("t", "http://192.0.2.1:8790", approval, "TOKEN", "text:\n> hi", "https://h.example.org:8443", "either")
    assert [a["action"] for a in both["actions"]] == ["http", "view", "http"]
    assert [a["label"] for a in both["actions"]] == ["Approve", "Read and approve", "Deny"]
    assert json.loads(both["actions"][0]["body"])["decision"] == "approve" and both["message"] == "text:\n> hi"
    page = notify.message("t", "http://192.0.2.1:8790", approval, "TOKEN", "text:\n> hi", "https://h.example.org:8443", "page")
    assert [a["action"] for a in page["actions"]] == ["view", "http"]
    assert notify.message("t", "http://192.0.2.1:8790", approval, "TOKEN", "d", "", True)["actions"][0]["action"] == "view"
    # text that does not fit a notification at all can only be approved on the page
    long = notify.message("t", "http://192.0.2.1:8790", approval, "TOKEN", "é" * 3000, "https://h.example.org:8443", "either")
    assert [a["action"] for a in long["actions"]] == ["view", "http"]
    fingerprint = notify.message("t", "http://192.0.2.1:8790", {**approval, "tier": "C"}, "TOKEN", "d",
                                 "https://h.example.org:8443", "either")
    assert "/c/" in fingerprint["actions"][0]["url"] and len(fingerprint["actions"]) == 2


def test_the_target_and_the_text_come_first_in_what_the_phone_shows(tmp_path):
    broker, _, phone, _, _ = make(tmp_path)
    act(broker, "home.tell", {"session": "4242", "text": "Please stop."})
    details = phone.sent[-1][2]
    assert details.startswith(f"Target, as found on that machine just now: {LINE}\nsession: 4242\ntext:\n"
                              + core.UNTRUSTED_START + "\n> Please stop.\n" + core.UNTRUSTED_END + "\nAction: home.tell")


# -- reading the last answer in parts ----------------------------------------------------------------------

def entry(kind: str, text: str) -> dict[str, Any]:
    return {"type": kind, "message": {"content": [{"type": "text", "text": text}]}}








# -- what the first review found ----------------------------------------------------------------------

def test_stop_pressed_while_the_notice_is_on_its_way_cancels_the_action(tmp_path):
    broker, runner, phone, _, _ = make(tmp_path)
    open_window(broker, phone)
    act(broker, "home.tell", {"session": "4242", "text": "first"})
    _, _, window_id, stop = phone.ran[-1]
    plain = phone.window_notice

    def stop_arrives_during_sending(title, text, wid, token, priority=2):
        plain(title, text, wid, token)
        assert broker.decide(window_id, stop, "stop")["ok"]  # the owner presses Stop on an earlier notice
    phone.window_notice = stop_arrives_during_sending
    out = act(broker, "home.tell", {"session": "4242", "text": "second"})
    out = wait_settled(broker, out["id"])
    assert out["state"] == st.CANCELLED and "was not done" in out["say"]
    assert len(ran(runner)) == 1  # only the first ran


def test_a_window_that_ends_while_the_notice_is_on_its_way_cancels_the_action(tmp_path):
    broker, runner, phone, clock, _ = make(tmp_path)
    open_window(broker, phone, "1")
    plain = phone.window_notice

    def slow(title, text, wid, token, priority=2):
        plain(title, text, wid, token)
        clock.now += 61
    phone.window_notice = slow
    out = act(broker, "home.tell", {"session": "4242", "text": "too slow"})
    assert wait_settled(broker, out["id"])["state"] == st.CANCELLED
    assert not ran(runner)


@pytest.mark.parametrize("what", ["stop", "end", "settings", "kill switch"])
def test_whatever_closes_the_window_after_the_request_was_let_in_still_cancels_it(tmp_path, what):
    """The gap the second review found: between the request being let in and the worker starting."""
    broker, runner, phone, clock, cfg_file = make(tmp_path)
    open_window(broker, phone)
    act(broker, "home.tell", {"session": "4242", "text": "first"})
    _, _, window_id, stop = phone.ran[-1]
    start = broker._start_now

    def closes_just_before_the_worker_starts(cfg, plan, record):
        if what == "stop":
            assert broker.decide(window_id, stop, "stop")["ok"]
        elif what == "end":
            clock.now += 61 * 60
        elif what == "settings":
            cfg_file.write_text(WINDOW_TOML + "\n# changed\n")
        else:
            (tmp_path / "STOP").write_text("")
        return start(cfg, plan, record)
    broker._start_now = closes_just_before_the_worker_starts
    out = act(broker, "home.tell", {"session": "4242", "text": "second"})
    settled = wait_settled(broker, out["id"])
    assert settled["state"] in (st.CANCELLED, st.REFUSED) and len(ran(runner)) == 1


@pytest.mark.parametrize("line", [
    "123:456 | work | | /home/owner/x",              # a session called "work |"
    "123:456 | work" + " " * 76 + " | /home/owner/x",  # "work", blanks, then more that was cut off
    "123:456 | work  | /home/owner/x",               # a trailing blank (a cleaned control character)
    "123:456 | work  x | /home/owner/x",             # doubled blanks inside
    "123:456 | work|x | /home/owner/x",
    "123:456 | wörk | /home/owner/x",
    "0:456 | work | /home/owner/x",
    "123:456 | work | other | /home/owner/x",        # a session really called "work | other"
    "123:456 | work | /home/owner/a | b",            # a folder with the separator in it
    "123:456 | " + "w" * 80 + " | /home/owner/x",    # a name long enough to have been cut
    "123:456 |  | /home/owner/x",                    # no name
    "123:456 | work",                               # not the three fields
])
def test_a_named_window_covers_only_a_session_whose_name_is_certain(tmp_path, line):
    broker, runner, phone, _, _ = make(tmp_path, line=line)
    open_window(broker, phone, "60", "work, " + "w" * 80)
    assert act(broker, "home.tell", {"session": "123", "text": "hello"})["state"] == st.PENDING
    assert not ran(runner) and not phone.ran


def test_a_window_for_all_sessions_covers_a_session_with_an_odd_name_too(tmp_path):
    broker, runner, phone, _, _ = make(tmp_path, line="123:456 | work | other | /home/owner/x")
    open_window(broker, phone, "60", "all")
    assert act(broker, "home.tell", {"session": "123", "text": "hello"})["state"] == st.DONE


def test_a_plain_name_with_single_blanks_is_certain(tmp_path):
    broker, runner, phone, _, _ = make(tmp_path, line="123:456 | docs automation | /home/owner/Projects/sample")
    open_window(broker, phone, "60", "docs automation")
    assert act(broker, "home.tell", {"session": "123", "text": "hello"})["state"] == st.DONE
    long_name = "w" * 61
    other, other_runner, other_phone, _, _ = make(tmp_path / "y" if (tmp_path / "y").mkdir() is None else tmp_path,
                                                  line=f"123:456 | {long_name} | /home/owner/x")
    open_window(other, other_phone, "60", long_name)
    assert act(other, "home.tell", {"session": "123", "text": "hello"})["state"] == st.PENDING








def test_window_notices_are_silent(tmp_path):
    from voice_broker.notify import LOW_PRIORITY, NtfyNotifier

    posted = []
    n = NtfyNotifier("http://127.0.0.1:1", "t", tmp_path / "tok", "http://192.0.2.1:8790")
    n._post = posted.append
    n.window_notice("Requested in your window (5 min left): home.tell", "details", "w" * 32, "STOP")
    assert posted[0]["priority"] == LOW_PRIORITY == 2 and posted[0]["actions"][0]["label"] == "Stop the window"
    assert json.loads(posted[0]["actions"][0]["body"]) == {"id": "w" * 32, "token": "STOP", "decision": "stop"}


# -- long windows: over 120 minutes takes the fingerprint and named sessions ----

LONG_TOML = WINDOW_TOML.replace("max_minutes = 120", "max_minutes = 360") + """
[actions."home.stop_windows"]
tier = "A"
internal = "stop_windows"
description = "Close every window"
"""


def long_world(tmp_path: Path):
    from test_broker import FakePasskeys
    world = make(tmp_path, LONG_TOML)
    world[0].passkeys = FakePasskeys()
    return world


def test_a_long_window_for_all_sessions_is_refused(tmp_path):
    broker, _, phone, _, _ = long_world(tmp_path)
    out = act(broker, "home.window", {"minutes": "121", "sessions": "all"})
    assert out["state"] == st.REFUSED and "must name its sessions" in out["say"] and not phone.sent
    assert act(broker, "home.window", {"minutes": "361", "sessions": "s1"})["state"] == st.REFUSED


def test_a_long_window_takes_the_fingerprint_not_a_tap(tmp_path):
    broker, runner, phone, _, _ = long_world(tmp_path)
    out = act(broker, "home.window", {"minutes": "360", "sessions": "sample-b9"})
    assert out["state"] == st.PENDING and "fingerprint" in out["say"]
    approval, token, details = phone.sent[-1]
    assert details.startswith("WINDOW of 360 minutes, for only these sessions: sample-b9")
    assert "until about" in details and "takes your fingerprint" in details
    tap = broker.decide(approval["id"], token, "approve")
    assert tap["ok"] is False and "fingerprint" in tap["reason"]
    broker.tier_c_options(approval["id"], token)
    purpose = broker.passkeys.issued[-1]
    assert broker.tier_c_confirm(approval["id"], token, {"for": purpose})["ok"] is True
    done = wait_settled(broker, approval["id"])
    assert done["state"] == st.DONE and "open for 360 minutes, until " in done["result"]["output"]
    # inside it, a covered action on that session runs at once
    assert act(broker, "home.tell", {"session": "4242", "text": "hi"})["state"] in (st.RUNNING, st.DONE)


def test_up_to_120_minutes_a_window_is_still_one_tap(tmp_path):
    broker, _, phone, _, _ = long_world(tmp_path)
    done, details = open_window(broker, phone, "120", "s1")
    assert "fingerprint" not in details and "until about" in details
    assert "until " in done["result"]["output"]


def test_stop_windows_closes_every_window_without_a_tap(tmp_path):
    broker, runner, phone, _, _ = long_world(tmp_path)
    open_window(broker, phone, "60", "all")
    assert act(broker, "home.tell", {"session": "s1", "text": "one"})["state"] in (st.RUNNING, st.DONE)
    out = act(broker, "home.stop_windows", None)
    assert out["state"] == st.DONE and "Closed 1 window" in out["result"]["output"]
    assert act(broker, "home.tell", {"session": "s1", "text": "two"})["state"] == st.PENDING
    again = act(broker, "home.stop_windows", None)
    assert "No window was open" in again["result"]["output"]


def test_120_minutes_for_all_sessions_is_still_one_tap(tmp_path):
    broker, _, phone, _, _ = long_world(tmp_path)
    _, details = open_window(broker, phone, "120", "all")
    assert "fingerprint" not in details


def test_a_long_named_window_does_not_cover_another_session(tmp_path):
    from test_broker import FakePasskeys
    broker, runner, phone, _, _ = make(tmp_path, LONG_TOML, line="77:1 | other-session | /home/owner/x")
    broker.passkeys = FakePasskeys()
    act(broker, "home.window", {"minutes": "300", "sessions": "sample-b9"})
    approval, token, _ = phone.sent[-1]
    broker.tier_c_options(approval["id"], token)
    assert broker.tier_c_confirm(approval["id"], token, {"for": broker.passkeys.issued[-1]})["ok"] is True
    wait_settled(broker, approval["id"])
    out = act(broker, "home.tell", {"session": "77", "text": "not this one"})
    assert out["state"] == st.PENDING and not ran(runner)


def test_stopping_works_even_when_the_hourly_cap_is_used_up(tmp_path):
    toml = LONG_TOML
    broker, runner, phone, _, cfg_file = make(tmp_path, toml)
    open_window(broker, phone, "60", "all")
    cap = config.load(cfg_file).max_instant_per_hour
    for n in range(cap):
        act(broker, "home.read", {"session": f"s{n}"})
    assert act(broker, "home.read", {"session": "one-more"})["state"] == st.REFUSED   # the cap is used up
    out = act(broker, "home.stop_windows", None)
    assert out["state"] == st.DONE and "Closed 1 window" in out["result"]["output"]


def test_a_flood_of_stops_records_nothing_and_takes_no_capacity(tmp_path):
    toml = LONG_TOML
    broker, runner, phone, _, cfg_file = make(tmp_path, toml)
    cap = config.load(cfg_file).max_instant_per_hour
    for _ in range(cap * 3):
        assert act(broker, "home.stop_windows", None)["state"] == st.DONE
        assert broker.store.count_since(0, ("A", "B", "C")) == 0       # nothing recorded
    assert not (tmp_path / "audit.jsonl").exists()                  # and nothing audited
    assert act(broker, "home.read", {"session": "s1"})["state"] != st.REFUSED   # capacity untouched
    open_window(broker, phone, "60", "all")
    before = [l for l in audit_lines(tmp_path) if l["event"] == "window_closed"]
    act(broker, "home.stop_windows", None)
    act(broker, "home.stop_windows", None)
    closed = [l for l in audit_lines(tmp_path) if l["event"] == "window_closed"]
    assert len(closed) - len(before) == 1                           # one per real closure


def test_a_remote_control_name_with_a_colon_is_certain(tmp_path):
    # Some clients put a prefix and a colon in front of a session's name.
    line = "4242:77 | Remote Control: update sample documentation | /home/owner/sample"
    broker, runner, phone, _, _ = make(tmp_path, line=line)
    open_window(broker, phone, "60", "Remote Control: update sample documentation, sample-voice")
    assert act(broker, "home.tell", {"session": "4242", "text": "hello"})["state"] == st.DONE
    other, _, other_phone, _, _ = make(tmp_path / "z" if (tmp_path / "z").mkdir() is None else tmp_path, line=line)
    open_window(other, other_phone, "60", "remote control")       # only part of its name: not covered
    assert act(other, "home.tell", {"session": "4242", "text": "hello"})["state"] == st.PENDING




def test_the_in_window_notice_goes_at_its_own_setting_low_by_default(tmp_path):
    """Only what needs a decision buzzes. In-window notices default to ntfy 2 (no sound,
    no buzz) and take ntfy.in_window_priority from the settings."""
    broker, _, phone, _, _ = make(tmp_path)
    open_window(broker, phone)
    act(broker, "home.tell", {"session": "4242", "text": "step one"})
    assert phone.priorities == [2]
    toml = WINDOW_TOML.replace('token_file = "/etc/voice-broker/ntfy-token"',
                               'token_file = "/etc/voice-broker/ntfy-token"\nin_window_priority = 3', 1)
    assert toml != WINDOW_TOML
    (tmp_path / "set").mkdir()
    broker, _, phone, _, _ = make(tmp_path / "set", toml)
    open_window(broker, phone)
    act(broker, "home.tell", {"session": "4242", "text": "step one"})
    assert phone.priorities == [3]
